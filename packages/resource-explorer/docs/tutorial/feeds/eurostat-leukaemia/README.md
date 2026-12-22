# Leukaemia deaths from Eurostat: a one-dataset open data feed

Resource Explorer adds open data by searching a portal. It cannot yet add a file from its download address alone. The
[data.json](data.json) here describes one Eurostat download, so Resource Explorer can read it as a small portal.

## Use it

1. Go to **Admin → Open data → Data portals** and register a portal:
   - **API kind:** `DCAT-AP`
   - **Base URL:** `https://raw.githubusercontent.com/odpi/egeria-trellis/main/packages/resource-explorer/docs/tutorial/feeds/eurostat-leukaemia/data.json`
2. Search it for `leukaemia`, tick the one row and import it into a work list.

Your Resource Explorer server needs to reach `raw.githubusercontent.com` and `ec.europa.eu`.

## What it describes

| | |
|---|---|
| Source | Eurostat, [`hlth_cd_asdr2`](https://ec.europa.eu/eurostat/databrowser/product/view/hlth_cd_asdr2): causes of death, standardised death rate by region |
| Filter | Leukaemia (ICD-10 C91-C95), both sexes, all ages, for the Netherlands, Romania and the United Kingdom |
| Size | About 3 KB, 34 rows |
| Years stated for the whole table | 2011 to 2023 |
| Years in the file on 2026-12-22 | Netherlands and Romania 2011 to 2023; United Kingdom 2011 to 2018 |

The years for the United Kingdom stop early, and that is the point of the example. After **Open Data Profile** and the scope
check have run, Resource Explorer shows "places with a shorter period: UK (2011 to 2018)". It does not yet read the stated years
from this kind of feed, so beside them it says "nothing stated", although `data.json` does state 2011 to 2023.

## License

The data belongs to Eurostat, and only its description is kept here. Eurostat's
[copyright notice](https://ec.europa.eu/eurostat/help/copyright-notice) lets you reuse its data if you acknowledge the source.
It does not allow commercial reuse of data for countries outside the EU, EFTA, and the EU acceding and candidate countries, so
read it before you use the United Kingdom rows commercially. Resource Explorer does not know this notice, so it shows the
license as stated and leaves commercial use undecided.
