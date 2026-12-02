# Owner-authorized product data access — Airwell HDH / Q18

Research date: 2026-12-02.

## Why this is a genuinely different path

The installed Airwell AW-HDH012-N91 (product reference 7SP023142) has Midea protocol identifier 00000Q18, subtype 0. Existing NetHome Plus C0 cloud reads work, but extended relay reads have failed and no valid V3 LAN session has been established. AirHome was successfully paired; no confirmed service-data read or notification subscription was found. See [the existing telemetry investigation](model-00000Q18-telemetry.md).

The European Union Data Act (Regulation (EU) 2023/2854), Article 4(1), gives users access to readily available product and related-service data and interpretive metadata, including continuous real-time provision where relevant and technically feasible. It does not oblige a manufacturer to create nonexistent telemetry, issue an unrestricted authentication secret, implement a new API regardless of feasibility, or disclose protected information. Article 3(1)'s direct-access design obligation has a later applicability date for products placed on the market after 12 September 2026; the Article 4 access route is distinct.

Sources:
- [Regulation (EU) 2023/2854, Article 4](https://eur-lex.europa.eu/eli/reg/2023/2854/oj)
- [European Commission explanation of the Data Act](https://digital-strategy.ec.europa.eu/en/factpages/data-act-explained)
- [Midea Europe EU Data Act notice](https://www.midea.com/nordics/eu-data-act), sections 2, 4, 5 and 8: product-specific sensor, operational and diagnostic data, machine-readable export and third-party transfer where available. Contact: DSB-Midea_Europe@intersoft-consulting.de.
- [NetHome Plus privacy agreement, 15 November 2023, sections 1.3 and 14](https://midea-air-us-east1.oss-us-east-1.aliyuncs.com/GDPR_License/OBM/english/OBM_Privacy_Agreement_en_v5.html): confirms appliance operation/status data and service logs are collected; DPO contact MideaDPO@midea.com. The term frequency of usage here is NOT compressor operating frequency.
- [Airwell AirHome official app listing](https://play.google.com/store/apps/details?id=com.airwell.airhome): support contact contact@airwell.com, developer support@airwell.com.

Midea Europe's notice may not itself govern an Airwell-branded product. Request that Airwell and/or the NetHome Plus service identify the relevant data holder and the supported method for this actual device. Neither public notice establishes that Fr/FT are retained or that a real-time endpoint is currently accessible. The subsequent authorized dispatch is recorded below.

## Ready-to-send technical request (no personal identifiers in repository)

Subject: Owner request for HDH/Q18 operational telemetry access — EU Data Act, Article 4

Dear Airwell / Midea Technical Support,

I own an Airwell AW-HDH012-N91, product reference 7SP023142, installed in Poland, with the original Wi-Fi module. The unit is registered in the NetHome Plus / AirHome ecosystem and identifies itself over the local network as Midea protocol model 00000Q18, subtype 0.

I would like to read the operating and diagnostic data of my own unit in my local Home Assistant installation, without changing its pairing or firmware. Basic remote status is available, but extended service measurements are not. Please confirm which of the following data are generated and readily available to you or the related-service provider:

- Actual and target compressor operating frequency (Fr/FT, Hz).
- Compressor current, voltage and power; total electrical input power and energy.
- Indoor and outdoor coil temperatures (T2/T3), discharge temperature (TP) and ambient temperatures.
- Actual indoor/outdoor fan speed, defrost state, operating duration and diagnostic events.

Under Article 4(1) of Regulation (EU) 2023/2854, please identify the supported owner-authorized means of access to those readily available data, preferably through a read-only local interface, authenticated API, event subscription, or machine-readable export, continuously and in real time where relevant and technically feasible. Please include units, timestamps, sampling/refresh interval and property definitions. If a data export rather than a live interface is available, please describe its format and how to obtain it. If the named data are not collected, stored or readily available, please specify which fields are unavailable and why. Please identify the appropriate data holder or service provider if your company is not responsible for this model.

I can provide the device serial number and proof of ownership privately upon request. I do not request access to any other customer's equipment or to internal shared credentials.

Kind regards

## Acceptance criteria

A supported interface or private export must return real measurements for this exact device before new HA entities are called measured compressor frequency, defrost, or coil temperatures. An official statement of nonavailability also resolves the cloud hypothesis. No changes to HA, pairing, credentials, or hardware are made by this research.

## Request dispatch (2026-12-02)

With the owner's express approval, the request above was sent to Airwell's published technical-support address and Midea Europe's published Data Act contact, with a copy to Midea's data protection office. Dispatch was confirmed by the mailbox provider. No serial number, unique MAC, account credentials, raw device packets, home address, or private correspondence identifiers were published or included in the technical request. A delivery/technical response is not yet established; the manufacturers may require private proof of ownership.

## Additional service ecosystem checks

- The older [Midea Air Butler application listing](https://app-1124352428.appstor.io/) advertises appliance self-diagnosis. The [manufacturer's domestic AC manual](https://assets.midea.com/ImageStore/112981/instructions/906389f44940d2e3cbb476304e547a08.pdf#page=8) says Air Butler can use the domestic Meiju account. No evidence of compatibility with this European NetHome/AirHome Q18 or a currently supported engineering data interface was found. Do not attempt another account or pairing solely on this basis.
- Russian Daichi remote monitoring is another hardware-backed solution. The [Daichi 2026 catalog](https://daichi.ru/upload/iblock/3d0/89yjsqkizhfwjx889xrt0xfuj64xe3bq/K1_%D0%91%D1%8B%D1%82%D0%BE%D0%B2%D1%8B%D0%B5%20%D0%BA%D0%BE%D0%BD%D0%B4%D0%B8%D1%86%D0%B8%D0%BE%D0%BD%D0%B5%D1%80%D1%8B_2026_DK26-02.01.04_190326_small.pdf#page=180) specifies separate CTRL-AC-S-31/32 UART controllers and optional physical sensors. This does not meet the stock-radio requirement.
- The [Midea ICS/MISA technical support catalog](https://www.midea.com/content/dam/midea-aem/id/PD-Midea-Atom-Catalogue-2024-12-25-V7-1.pdf#page=6) describes technical documentation, parts, fault lookup and inquiries, not a confirmed live HDH telemetry interface.
- The PDF text was indexed; attempts to render the relevant pages using the web screenshot tool failed. These findings are documentation comparisons, not live service tests.
- The ongoing [NetHome authorization report](https://github.com/home-assistant/core/issues/180429) still includes recent successful migration reports for other users, not a working alternative for this unit without re-pairing.

No firmware, integration configuration or device changes were made. There is still no measured Fr/FT from the installed stock radio.
