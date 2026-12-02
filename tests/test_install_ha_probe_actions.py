"""Offline installer tests: preserve YAML, bound actions, restore failed installs."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jinja2 import Environment, StrictUndefined


TOOLS = Path(__file__).resolve().parents[1] / "tools"
spec = importlib.util.spec_from_file_location("install_ha_probe_actions", TOOLS / "install-ha-probe-actions.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.main = self.base / "configuration.yaml"

    def plan(self, text):
        self.main.write_text(text)
        return installer.plan_configuration(self.base)

    def assert_error(self, code, function, *args):
        with self.assertRaises(installer.InstallError) as error:
            function(*args)
        self.assertEqual(error.exception.code, code)

    def test_inline_mapping_preserves_other_commands_and_root_sections(self):
        original = ('default_config:\n# private config stays local\nshell_command:\n'
                    '  haierpi_adaptive_logs: >-\n    ssh haierpi cat /var/log/adaptive.log\n'
                    '\nautomation: !include automations.yaml\n')
        path, data, managed = self.plan(original)
        self.assertEqual(path, self.main)
        self.assertFalse(managed)
        expected = original.replace('automation:', installer.render_block('  ') + 'automation:')
        self.assertEqual(data.decode(), expected)
        self.assertEqual(self.main.read_text(), original)
        self.main.write_bytes(data)
        self.assertEqual(installer.plan_configuration(self.base), (path, data, True))

    def test_root_addition_preserves_existing_package_include_and_is_idempotent(self):
        original = 'homeassistant:\n  packages: !include_dir_named packages\ndefault_config:\n'
        path, data, _ = self.plan(original)
        self.assertEqual(data.decode(), original + '\n' + installer.render_block(root=True))
        self.main.write_bytes(data)
        self.assertEqual(installer.plan_configuration(self.base), (path, data, True))

    def test_single_include_changes_only_included_mapping(self):
        included = self.base / 'shell.yaml'
        original = 'haierpi_adaptive_logs: "cat /config/adaptive.log"\n'
        included.write_text(original)
        root = 'shell_command: !include "shell.yaml" # keep comment\n'
        path, data, managed = self.plan(root)
        self.assertEqual(path, included)
        self.assertTrue(data.decode().startswith(original))
        self.assertFalse(managed)
        self.assertEqual(self.main.read_text(), root)
        included.write_bytes(data)
        self.assertEqual(installer.plan_configuration(self.base), (path, data, True))

    def test_directory_include_creates_only_dedicated_mapping(self):
        directory = self.base / 'shell_commands'
        directory.mkdir()
        existing = directory / 'haier.yaml'
        existing.write_text('haierpi_adaptive_logs: "old command"\n')
        path, data, _ = self.plan('shell_command: !include_dir_merge_named shell_commands\n')
        self.assertEqual(path, directory / 'midea_cloud_probe_actions.yaml')
        self.assertEqual(data.decode(), installer.render_block())
        self.assertEqual(existing.read_text(), 'haierpi_adaptive_logs: "old command"\n')
        path.write_bytes(data)
        self.assertEqual(installer.plan_configuration(self.base), (path, data, True))

    def test_three_original_commands_remain_static_and_one_compare_is_added(self):
        text = installer.render_block(root=True)
        self.assertNotIn('{{', text)
        self.assertNotIn('-I ', text)
        for mode, name in zip(installer.MODES, installer.LEGACY_COMMANDS):
            self.assertIn(f'{name}: "python3 -E -s {installer.CORE_SCRIPT} {mode}"', text)
        self.assertEqual(len([line for line in text.splitlines() if 'python3 ' in line]), 4)
        self.assertEqual(text.count('midea_cloud_probe_compare:'), 1)

    def test_compare_template_renders_only_literals_for_allowed_or_hostile_inputs(self):
        template = Environment(undefined=StrictUndefined).from_string(installer.COMPARE_ARGUMENT)
        for value in installer.COMPARE_VARIANTS:
            self.assertEqual(template.render(variant=value), value)
        for value in ('group1', 'state_lua; touch /tmp/unwanted', '$(whoami)', '`id`',
                      'group4_lua\nother', '{{7*7}}', '"; python3 -c bad', '', None, 123, [], {}):
            with self.subTest(value=value):
                self.assertEqual(template.render(variant=value), 'invalid_variant')
        self.assertEqual(template.render(), 'invalid_variant')
        self.assertEqual(set(installer.COMPARE_VARIANTS), {
            'state_lua', 'group1_compact', 'group4_lua', 'group4_compact',
            'appliance_info', 'capabilities_lua_first', 'capabilities_lua_second',
            'lan_discovery', 'lan_state', 'lan_group1', 'lan_group1_compact',
            'lan_group4_lua', 'lan_group4_compact',
            'state_uart', 'group1_homekit', 'group4_uart', 'group4_iobroker',
            'group4_nodered', 'capabilities_nodered',
            'group0_compact', 'group3_compact', 'humidity_b1', 'louver_vertical_b1',
            'state_full_relay', 'group1_full_relay', 'state_wait_relay', 'group1_wait_relay',
        })

    def test_exact_legacy_blocks_upgrade_in_supported_locations(self):
        for root, indent in ((True, ''), (False, '  ')):
            with self.subTest(root=root):
                prefix = '# keep header\n' + ('' if root else 'shell_command:\n  old: "keep"\n')
                legacy = installer.render_block(indent, root=root, legacy=True)
                original = prefix + legacy + 'automation: !include automations.yaml\n'
                self.main.write_text(original)
                path, data, managed = installer.plan_configuration(self.base)
                self.assertTrue(managed)
                self.assertEqual(path, self.main)
                self.assertEqual(data.decode(), original.replace(legacy, installer.render_block(indent, root=root)))
                self.assertEqual(self.main.read_text(), original)
                self.assertEqual(installer.owned_command_names(self.main, base=self.base), set(installer.LEGACY_COMMANDS))
        included = self.base / 'commands.yaml'
        included.write_text('old: "keep"\n' + installer.render_block(legacy=True))
        self.main.write_text('shell_command: !include commands.yaml\n')
        path, data, managed = installer.plan_configuration(self.base)
        self.assertEqual(path, included)
        self.assertTrue(managed)
        self.assertEqual(data.decode(), 'old: "keep"\n' + installer.render_block())
        directory = self.base / 'commands'
        directory.mkdir()
        target = directory / 'midea_cloud_probe_actions.yaml'
        target.write_text(installer.render_block(legacy=True))
        self.main.write_text('shell_command: !include_dir_merge_named commands\n')
        self.assertEqual(installer.plan_configuration(self.base), (target, installer.render_block().encode(), True))

    def test_locally_changed_legacy_block_is_not_upgraded(self):
        original = installer.render_block(root=True, legacy=True).replace('baseline_short"', 'different"')
        self.main.write_text(original)
        self.assert_error('managed_changed', installer.plan_configuration, self.base)
        self.assertEqual(self.main.read_text(), original)

    def test_compare_name_conflict_is_found_beside_legacy_block(self):
        self.main.write_text(installer.render_block(root=True, legacy=True) +
                             '  midea_cloud_probe_compare: "unrelated command"\n')
        self.assert_error('command_conflict', installer.plan_configuration, self.base)

    def test_existing_install_upgrade_updates_manifest_and_rolls_back_failed_reload(self):
        for old_schema, fail_reload in ((1, False), (1, True), (2, False), (2, True),
                                       (3, False), (3, True), (4, False), (4, True),
                                       (5, False), (5, True), (6, False), (6, True)):
            with self.subTest(old_schema=old_schema, fail_reload=fail_reload), tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary)
                main = base / 'configuration.yaml'
                old_config = '# keep original\n' + installer.render_block(
                    root=True, legacy=old_schema == 1, pr7=old_schema == 2,
                    pr8=old_schema == 3, pr9=old_schema == 4, pr11=old_schema == 5,
                    schema6=old_schema == 6)
                main.write_text(old_config)
                directory = base / 'midea-diagnostics' / 'core-actions'
                directory.mkdir(parents=True, mode=0o700)
                old_names = installer.SOURCE_FILES if old_schema >= 4 else installer.LEGACY_SOURCE_FILES
                old_sources = {name: b'# old installed source\n' for name in old_names}
                new_sources = {name: b'# new installed source\n' for name in installer.SOURCE_FILES}
                for name, data in old_sources.items():
                    (directory / name).write_bytes(data)
                manifest = {'owner': installer.OWNER, 'revision': 'a' * 40,
                            'configuration': 'configuration.yaml',
                            'files': {name: installer.sha256(data) for name, data in old_sources.items()}}
                if old_schema >= 2:
                    manifest.update(action_schema_version=old_schema, commands=list(installer.COMMANDS))
                old_manifest = json.dumps(manifest).encode()
                (directory / installer.MANIFEST).write_bytes(old_manifest)
                api = Mock()
                previous = {'reload', 'haierpi_adaptive_logs'} | set(installer.LEGACY_COMMANDS)
                if old_schema >= 2:
                    previous.add(installer.COMPARE_NAME)
                api.commands.side_effect = [previous, previous if fail_reload else previous | {installer.COMPARE_NAME}]
                if fail_reload:
                    api.reload.side_effect = [installer.InstallError('api_unreachable'), None]
                with patch.object(installer, 'LocalAPI', return_value=api), \
                        patch.object(installer, 'download_sources', return_value=new_sources), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    args = SimpleNamespace(ha_config=str(base), revision='b' * 40)
                    if fail_reload:
                        self.assert_error('api_unreachable', installer.run, args)
                    else:
                        self.assertEqual(installer.run(args), 0)
                if fail_reload:
                    self.assertEqual(main.read_text(), old_config)
                    self.assertEqual((directory / installer.MANIFEST).read_bytes(), old_manifest)
                    for name, data in old_sources.items():
                        self.assertEqual((directory / name).read_bytes(), data)
                    if old_schema < 4:
                        self.assertFalse((directory / 'lan_read_transport.py').exists())
                    self.assertEqual(api.reload.call_count, 2)
                else:
                    updated = json.loads((directory / installer.MANIFEST).read_bytes())
                    self.assertEqual(updated['revision'], 'b' * 40)
                    self.assertEqual(updated['action_schema_version'], 7)
                    self.assertEqual(updated['commands'], list(installer.COMMANDS))
                    self.assertEqual(updated['compare_variants'], list(installer.COMPARE_VARIANTS))
                    self.assertEqual(main.read_text(), '# keep original\n' + installer.render_block(root=True))
                    for name, data in new_sources.items():
                        self.assertEqual((directory / name).read_bytes(), data)

    def test_registered_compare_action_is_not_claimed_by_a_legacy_block(self):
        self.main.write_text(installer.render_block(root=True, legacy=True))
        api = Mock()
        api.commands.return_value = {'reload'} | set(installer.COMMANDS)
        with patch.object(installer, 'LocalAPI', return_value=api), \
                patch.object(installer, 'download_sources') as download:
            self.assert_error('command_conflict', installer.run,
                              SimpleNamespace(ha_config=str(self.base), revision='a' * 40))
        download.assert_not_called()

    def test_exact_pr7_blocks_upgrade_in_inline_include_and_directory_layouts(self):
        inline = 'shell_command:\n  old: "keep"\n' + installer.render_block('  ', pr7=True)
        self.main.write_text(inline)
        self.assertEqual(installer.plan_configuration(self.base), (
            self.main, ('shell_command:\n  old: "keep"\n' + installer.render_block('  ')).encode(), True))
        included = self.base / 'commands.yaml'
        included.write_text('old: "keep"\n' + installer.render_block(pr7=True))
        self.main.write_text('shell_command: !include commands.yaml\n')
        self.assertEqual(installer.plan_configuration(self.base), (
            included, ('old: "keep"\n' + installer.render_block()).encode(), True))
        directory = self.base / 'commands'
        directory.mkdir()
        target = directory / 'midea_cloud_probe_actions.yaml'
        target.write_text(installer.render_block(pr7=True))
        self.main.write_text('shell_command: !include_dir_merge_named commands\n')
        self.assertEqual(installer.plan_configuration(self.base), (target, installer.render_block().encode(), True))

    def test_locally_changed_pr7_template_is_not_claimed(self):
        text = installer.render_block(root=True, pr7=True).replace('invalid_variant', 'arbitrary_mode')
        self.main.write_text(text)
        self.assert_error('managed_changed', installer.plan_configuration, self.base)
        self.assertEqual(self.main.read_text(), text)

    def test_exact_pr8_include_upgrades_but_modified_template_is_rejected(self):
        included = self.base / 'commands.yaml'
        included.write_text('old: "keep"\n' + installer.render_block(pr8=True))
        self.main.write_text('shell_command: !include commands.yaml\n')
        self.assertEqual(installer.plan_configuration(self.base), (
            included, ('old: "keep"\n' + installer.render_block()).encode(), True))
        included.write_text(installer.render_block(pr8=True).replace('invalid_variant', 'different'))
        self.assert_error('managed_changed', installer.plan_configuration, self.base)

    def test_old_manifest_cannot_claim_an_untracked_lan_module(self):
        directory = self.base / 'core-actions'
        directory.mkdir()
        files = {name: b'# existing code\n' for name in installer.LEGACY_SOURCE_FILES}
        for name, data in files.items():
            (directory / name).write_bytes(data)
        manifest = {'owner': installer.OWNER, 'configuration': 'configuration.yaml',
                    'files': {name: installer.sha256(data) for name, data in files.items()}}
        (directory / installer.MANIFEST).write_text(json.dumps(manifest))
        installer.validate_managed_files(directory, 'configuration.yaml')
        (directory / 'lan_read_transport.py').write_text('# user maintained\n')
        self.assert_error('managed_changed', installer.validate_managed_files, directory, 'configuration.yaml')

    def test_exact_pr9_and_pr11_blocks_upgrade_and_modified_templates_are_rejected(self):
        for version in ('pr9', 'pr11'):
            with self.subTest(version=version):
                previous = {version: True}
                original = 'shell_command:\n  old: "keep"\n' + installer.render_block('  ', **previous)
                self.main.write_text(original)
                self.assertEqual(installer.plan_configuration(self.base), (
                    self.main, ('shell_command:\n  old: "keep"\n' + installer.render_block('  ')).encode(), True))
                included = self.base / f'{version}-commands.yaml'
                included.write_text('old: "keep"\n' + installer.render_block(**previous))
                self.main.write_text(f'shell_command: !include {version}-commands.yaml\n')
                self.assertEqual(installer.plan_configuration(self.base), (
                    included, ('old: "keep"\n' + installer.render_block()).encode(), True))
                included.write_text(installer.render_block(**previous).replace('lan_state', 'arbitrary_mode'))
                self.assert_error('managed_changed', installer.plan_configuration, self.base)
                directory = self.base / f'{version}-commands'
                directory.mkdir()
                target = directory / 'midea_cloud_probe_actions.yaml'
                target.write_text(installer.render_block(**previous))
                self.main.write_text(f'shell_command: !include_dir_merge_named {version}-commands\n')
                self.assertEqual(installer.plan_configuration(self.base), (
                    target, installer.render_block().encode(), True))

    def test_conflicts_edited_markers_and_duplicate_roots_are_refused(self):
        cases = [
            ('shell_command:\n  midea_cloud_probe_group1: "something else"\n', 'command_conflict'),
            ('shell_command: {}\nshell_command: {}\n', 'config_layout'),
            (installer.render_block(root=True).replace('python3 -E', 'python3 -I'), 'managed_changed'),
            (installer.render_block(root=True) + 'shell_command:\n  other: "x"\n', 'config_layout'),
            ('rest_command:\n' + installer.render_block('  '), 'managed_changed'),
        ]
        for text, code in cases:
            with self.subTest(code=code, text=text):
                self.main.write_text(text)
                self.assert_error(code, installer.plan_configuration, self.base)
                self.assertEqual(self.main.read_text(), text)

    def test_ambiguous_yaml_and_escaping_includes_are_refused(self):
        for text in ('shell_command: {}\n', 'shell_command: *commands\n',
                     '<<: *defaults\n', '"<<": *defaults\n',
                     '"shell_\\u0063ommand": {}\n',
                     'shell_command:\n  <<: *commands\n',
                     '---\ndefault_config:\n---\nshell_command:\n'):
            with self.subTest(text=text):
                self.main.write_text(text)
                self.assert_error('config_layout', installer.plan_configuration, self.base)
        for name in ('../shell.yaml', '/etc/passwd'):
            self.main.write_text(f'shell_command: !include {name}\n')
            self.assert_error('unsafe_path', installer.plan_configuration, self.base)
        (self.base / 'linked.yaml').symlink_to('/etc/passwd')
        self.main.write_text('shell_command: !include linked.yaml\n')
        self.assert_error('unsafe_path', installer.plan_configuration, self.base)

    def test_crlf_comments_and_existing_final_newline_are_preserved(self):
        original = b'default_config:\r\nshell_command:\r\n  existing: "echo ok"\r\n'
        self.main.write_bytes(original)
        _, data, _ = installer.plan_configuration(self.base)
        self.assertTrue(data.startswith(original))
        self.assertNotIn(b'\n', data.replace(b'\r\n', b''))

    def test_sibling_include_conflict_is_found_recursively(self):
        nested = self.base / 'commands' / 'nested'
        nested.mkdir(parents=True)
        self.main.write_text('shell_command: !include_dir_merge_named commands\n')
        path, data, _ = installer.plan_configuration(self.base)
        path.write_bytes(data)
        installer.check_referenced_configurations(self.base, path)
        (nested / 'unexpected.yaml').write_text('midea_cloud_probe_baseline_short: "echo unexpected"\n')
        self.assert_error('command_conflict', installer.check_referenced_configurations, self.base, path)

    def test_packages_follow_included_homeassistant_and_nested_package_includes(self):
        package = self.base / 'packages' / 'nested'
        package.mkdir(parents=True)
        self.main.write_text('homeassistant: !include homeassistant.yaml\n' + installer.render_block(root=True))
        (self.base / 'homeassistant.yaml').write_text('packages: !include_dir_named packages\n')
        (package / 'device.yaml').write_text('shell_command: !include commands.yaml\n')
        (package / 'commands.yaml').write_text('old_command: "echo ok"\n')
        installer.check_referenced_configurations(self.base, self.main)
        (package / 'commands.yaml').write_text('midea_cloud_probe_group1: "echo unexpected"\n')
        self.assert_error('command_conflict', installer.check_referenced_configurations, self.base, self.main)

    def test_flow_mapping_cannot_hide_a_duplicate_in_sibling_or_package(self):
        directory = self.base / 'commands'
        directory.mkdir()
        self.main.write_text('shell_command: !include_dir_merge_named commands\n')
        edited, _, _ = installer.plan_configuration(self.base)
        for content in ('{midea_cloud_probe_baseline_short: "echo unexpected"}\n',
                        'package: {shell_command: {"midea_cloud_probe_group1": "echo unexpected"}}\n'):
            (directory / 'other.yaml').write_text(content)
            self.assert_error('command_conflict', installer.check_referenced_configurations, self.base, edited)

    def test_ambiguous_package_sources_and_escaped_duplicate_keys_are_refused(self):
        for value in ('!secret hidden_packages', '*hidden', '{shell_command: {midea_cloud_probe_group1: x}}'):
            self.main.write_text('homeassistant:\n  packages: ' + value + '\n')
            code = 'command_conflict' if value.startswith('{') else 'config_layout'
            self.assert_error(code, installer.check_referenced_configurations, self.base, self.main)
        self.main.write_text('shell_command:\n  "midea_cloud_probe_\\u0067roup1": x\n')
        self.assert_error('config_layout', installer.check_referenced_configurations, self.base, self.main)

    def test_default_ha_empty_includes_and_missing_themes_install_successfully(self):
        original = ('default_config:\nhomeassistant: {}\nfrontend:\n'
                    '  themes: !include_dir_merge_named themes\n'
                    'automation: !include automations.yaml\n'
                    'script: !include scripts.yaml\nscene: !include scenes.yaml\n'
                    'shell_command:\n  haierpi_adaptive_logs: "existing command"\n')
        self.main.write_text(original)
        files = {'automations.yaml': '[]\n', 'scripts.yaml': '{} # empty scripts\n',
                 'scenes.yaml': '# generated by HA\n[ ]\n'}
        for name, content in files.items():
            (self.base / name).write_text(content)
        api = Mock()
        previous = {'reload', 'haierpi_adaptive_logs'}
        api.commands.side_effect = [previous, previous | set(installer.COMMANDS)]
        sources = {name: b'# offline test fixture\n' for name in installer.SOURCE_FILES}
        with patch.object(installer, 'LocalAPI', return_value=api), \
                patch.object(installer, 'download_sources', return_value=sources), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            result = installer.run(SimpleNamespace(ha_config=str(self.base), revision='a' * 40))
        self.assertEqual(result, 0)
        self.assertTrue(self.main.read_text().startswith(original))
        self.assertFalse((self.base / 'themes').exists())
        for name, content in files.items():
            self.assertEqual((self.base / name).read_text(), content)
        api.check.assert_called_once_with()
        api.reload.assert_called_once_with()
        self.assertEqual(api.commands.call_count, 2)

    def test_missing_optional_include_directory_is_allowed_but_file_or_symlink_is_not(self):
        self.main.write_text('frontend:\n  themes: !include_dir_merge_named themes\n')
        installer.check_referenced_configurations(self.base, self.main)
        themes = self.base / 'themes'
        themes.write_text('not a directory')
        self.assert_error('config_layout', installer.check_referenced_configurations, self.base, self.main)
        themes.unlink()
        themes.symlink_to(self.base / 'missing')
        self.assert_error('unsafe_path', installer.check_referenced_configurations, self.base, self.main)

    def test_scanner_error_reports_only_relative_path_line_and_fixed_reason(self):
        directory = self.base / 'nested'
        directory.mkdir()
        self.main.write_text('script: !include nested/scripts.yaml\n')
        (directory / 'scripts.yaml').write_text('# comment\n\n{private_account: super-secret-password}\n')
        with self.assertRaises(installer.InstallError) as error:
            installer.check_referenced_configurations(self.base, self.main)
        self.assertEqual(error.exception.path, 'nested/scripts.yaml')
        self.assertEqual(error.exception.line, 3)
        self.assertEqual(error.exception.reason, 'root_collection')
        message = str(error.exception)
        self.assertIn('nested/scripts.yaml:3', message)
        for value in ('private_account', 'super-secret-password', str(self.base)):
            self.assertNotIn(value, message)

    def test_edited_yaml_errors_include_precise_line_without_secret_values(self):
        self.main.write_text('# header\nshell_command: !secret super-secret-password\n')
        with self.assertRaises(installer.InstallError) as error:
            installer.plan_configuration(self.base)
        self.assertEqual(error.exception.path, 'configuration.yaml')
        self.assertEqual(error.exception.line, 2)
        self.assertEqual(error.exception.reason, 'shell_command_shape')
        self.assertNotIn('super-secret-password', str(error.exception))
        (self.base / 'commands.yaml').write_text('# header\n\n[secret-password]\n')
        self.main.write_text('shell_command: !include commands.yaml\n')
        with self.assertRaises(installer.InstallError) as error:
            installer.plan_configuration(self.base)
        self.assertEqual(error.exception.path, 'commands.yaml')
        self.assertEqual(error.exception.line, 3)
        self.assertEqual(error.exception.reason, 'root_mapping')
        self.assertNotIn('secret-password', str(error.exception))

    def test_managed_sources_require_manifest_and_unchanged_hashes(self):
        directory = self.base / 'core-actions'
        directory.mkdir()
        installer.validate_managed_files(directory, 'configuration.yaml')
        sources = {name: b'# original\n' for name in installer.SOURCE_FILES}
        for name, data in sources.items():
            (directory / name).write_bytes(data)
        self.assert_error('managed_changed', installer.validate_managed_files, directory, 'configuration.yaml')
        manifest = {'owner': installer.OWNER, 'configuration': 'configuration.yaml',
                    'files': {name: installer.sha256(data) for name, data in sources.items()}}
        (directory / installer.MANIFEST).write_text(json.dumps(manifest))
        installer.validate_managed_files(directory, 'configuration.yaml')
        (directory / installer.SOURCE_FILES[0]).write_text('# user change\n')
        self.assert_error('managed_changed', installer.validate_managed_files, directory, 'configuration.yaml')

    def transaction_fixture(self):
        self.main.write_bytes(b'password: "local secret"\n')
        self.main.chmod(0o640)
        work = self.base / 'midea-diagnostics'
        work.mkdir(mode=0o700)
        new = work / 'new.py'
        writes = {new: b'# new source\n', self.main: b'default_config:\n'}
        previous = {'reload', 'haierpi_adaptive_logs'}
        api = Mock()
        api.commands.return_value = previous | set(installer.COMMANDS)
        return writes, api, previous, new

    def test_successful_transaction_uses_private_backups_outside_yaml_include(self):
        writes, api, previous, new = self.transaction_fixture()
        backup = installer.install_transaction(self.base, writes, api, previous)
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o700)
        self.assertEqual(backup.parent, self.base / 'midea-diagnostics' / 'backups')
        self.assertEqual(stat.S_IMODE(self.main.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(new.stat().st_mode), 0o600)
        self.assertEqual((backup / '01.bak').read_bytes(), b'password: "local secret"\n')
        for item in backup.iterdir():
            self.assertEqual(stat.S_IMODE(item.stat().st_mode), 0o600)
            self.assertNotEqual(item.suffix, '.yaml')
        api.check.assert_called_once_with()
        api.reload.assert_called_once_with()

    def test_failed_config_check_restores_exact_bytes_and_does_not_reload(self):
        writes, api, previous, new = self.transaction_fixture()
        api.check.side_effect = installer.InstallError('check_failed')
        self.assert_error('check_failed', installer.install_transaction, self.base, writes, api, previous)
        self.assertEqual(self.main.read_bytes(), b'password: "local secret"\n')
        self.assertEqual(stat.S_IMODE(self.main.stat().st_mode), 0o640)
        self.assertFalse(new.exists())
        api.reload.assert_not_called()

    def test_failed_reload_restores_files_and_reloads_previous_configuration(self):
        writes, api, previous, new = self.transaction_fixture()
        api.reload.side_effect = [installer.InstallError('api_unreachable'), None]
        api.commands.return_value = previous
        self.assert_error('api_unreachable', installer.install_transaction, self.base, writes, api, previous)
        self.assertEqual(api.reload.call_count, 2)
        self.assertFalse(new.exists())
        self.assertEqual(self.main.read_bytes(), b'password: "local secret"\n')

    def test_lost_existing_command_is_failure_and_restores_runtime(self):
        writes, api, previous, _ = self.transaction_fixture()
        api.commands.side_effect = [set(installer.COMMANDS) | {'reload'}, previous]
        self.assert_error('verify_failed', installer.install_transaction, self.base, writes, api, previous)
        self.assertEqual(api.reload.call_count, 2)

    def test_unconfirmed_rollback_is_reported_without_leaking_original_error(self):
        writes, api, previous, _ = self.transaction_fixture()
        api.reload.side_effect = RuntimeError('Bearer super-secret-token')
        self.assert_error('rollback_failed', installer.install_transaction, self.base, writes, api, previous)

    def test_fixed_api_paths_token_is_never_in_error_and_redirects_are_blocked(self):
        with patch.dict(os.environ, {'SUPERVISOR_TOKEN': 'super-secret-token'}):
            api = installer.LocalAPI()
        api._opener = Mock()
        api._opener.open.side_effect = RuntimeError('Bearer super-secret-token')
        with self.assertRaises(installer.InstallError) as error:
            api.call('GET', '/core/api/services')
        self.assertNotIn('super-secret-token', str(error.exception))
        request = api._opener.open.call_args.args[0]
        self.assertEqual(request.full_url, 'http://supervisor/core/api/services')
        self.assertEqual(request.get_header('Authorization'), 'Bearer super-secret-token')
        self.assert_error('api_error', api.call, 'POST', '/core/restart')
        self.assert_error('redirect_rejected', installer.NoRedirect().redirect_request,
                          None, None, 302, 'moved', {}, 'https://other.invalid/')

    def test_api_checks_result_and_requires_registered_shell_domain(self):
        with patch.dict(os.environ, {'SUPERVISOR_TOKEN': 'token'}):
            api = installer.LocalAPI()
        api.call = Mock(return_value={'result': 'error', 'message': 'private config'})
        self.assert_error('check_failed', api.check)
        api.call.assert_called_with('POST', '/core/check', timeout=90)
        api.call.return_value = []
        self.assert_error('api_response', api.commands)
        api.call.return_value = [{'domain': 'shell_command', 'services': {'reload': {}, 'old': {}}}]
        self.assertEqual(api.commands(), {'reload', 'old'})

    def test_mutable_revision_is_rejected_before_download(self):
        for revision in ('main', '77fa311', 'a' * 39, 'A' * 40, '../' + 'a' * 40):
            self.assert_error('invalid_revision', installer.download_sources, revision)

    def test_main_sanitizes_unexpected_errors(self):
        output = io.StringIO()
        with patch.object(installer, 'run', side_effect=ValueError('secret-password')):
            with contextlib.redirect_stderr(output):
                self.assertEqual(installer.main(['--revision', 'a' * 40]), 1)
        self.assertIn('ValueError', output.getvalue())
        self.assertNotIn('secret-password', output.getvalue())


if __name__ == '__main__':
    unittest.main()
