# divvy-history-parser
parsing my divvy history to visualize my trips

# summary
1. chrome extension for ripping html from divvy website
2. parser for ripping the data from html. TODO - date-version this
3. tool for mapping meaning of stations. TODO - build this

# usage
takes an html file of data stripped from the divvy website, just the <div class="Components__Wrapper-sc-1ff1hfy-0 kHAWET"> and nothing higher in the chain

# sample data
- `data/2026/Ride history _ Divvy-1735000000000.html` — current valid, up-to-date full-page capture from the extension after Rip All Rides; use this for current parser/app testing.
- `data/2026/divvy_rip_20240115.html` — point-in-time snapshot of the Divvy page when the extension was built; first two rides expanded, remaining collapsed, Show More button present. Use for regression/quarantine checks.
- `data/2025/single.html`, `data/2025/double.html`, `data/2025/24_hist.html` — older parser samples; `data/2025/double.json` is exploratory html-to-json output.
