# Bike-Share Pricing: Members vs. Non-Members

The Cost step models two tiers only — non-member single ride and annual member.
Day passes, monthly memberships, and reduced-fare programs are documented here
for reference but are not modeled. `app/pricing.py` holds the machine-readable
rate profiles (`CHICAGO`, `NYC`, `DC`); this file is the source of truth and
records where each rate was verified. The three-city comparison in
`plans/pricing.md` is the reference for rates the official pages do not
publish — notably the lock-to parking fees and the NYC ebike fare caps
(flagged inline below).

## Chicago — Divvy

Sources: this file's original Divvy research; re-verified 2026-12-27.

### Upfront Costs & Passes
* **Non-Member (Single Ride):** $0 upfront (pay per ride)
* **Non-Member (Day Pass):** $19.90 for 24 hours of unlimited 3-hour classic bike rides
* **Annual Membership:** $143.90/year (often discounted to $99/year for new members)
* **Divvy for Everyone (D4E):** $5/year (for qualifying low-income Chicago and Evanston residents)

### Ride & Unlock Rates

| Feature / Vehicle | Non-Member (Single Ride) | Non-Member (Day Pass) | Annual Member | Divvy for Everyone (D4E) |
| :--- | :--- | :--- | :--- | :--- |
| **Unlock Fee** | $1.00 | $0 (Classic) / $0 (E-bike) | $0 (Free) | $0 (Classic & Scooter) / $10 credit toward e-bike unlocks |
| **Classic Bike** | $0.20 / min | Free up to 3 hrs ($0.20/min after) | Free up to 45 mins ($0.20/min after) | Free up to 45 mins ($0.05/min after) |
| **E-Bike** | $0.44 / min | $0.44 / min | $0.20 / min (capped at $6.00 for mins 31–45) | $0.05 / min |
| **Scooter** | $0.44 / min | $1.00 unlock + $0.44 / min | $0.34 / min | $0.10 / min |
| **Out-of-Station Parking** | $3.00 | $3.00 | $2.00 ($0 next to full station) | $1.10 |

### Modeling Notes
* The modeled annual-member classic free window defaults to **60 minutes**
  (configurable in Cost settings), not the 45 minutes in the table above.
* The Chicago transaction tax (default **15%**) applies to e-bike rides only.
* Out-of-station parking applies to e-bike rides only and is modeled
  probabilistically (default 18.75% occurrence, configurable/manual/observed).

## New York City — Citi Bike

Sources: https://www.citibikenyc.com/pricing and the Citi Bike help center
("Ride pricing", "Annual membership"), verified 2026-12-27.

### Plans & Passes
* **Single Ride:** $4.99 — includes one classic bike ride up to 30 minutes;
  every minute after that is $0.41/min.
* **Day Pass:** $25/day — unlimited 30-minute classic bike rides within 24
  hours; rides longer than 30 minutes cost $0.41/min extra.
* **Annual Membership:** $239/year (or $19.92/month) — free unlocks, unlimited
  45-minute classic rides, discounted e-bike rate.
* **Lyft Pink All Access:** $199/year — same Citi Bike ride terms.
* **Reduced Fare Bike Share:** $5/month for NYCHA residents and SNAP
  recipients.

### Ride & Unlock Rates

| Feature / Vehicle | Single Ride / Day Pass | Annual Member / Lyft Pink |
| :--- | :--- | :--- |
| **Unlock Fee** | $4.99 | Free |
| **Classic Bike** | First 30 min included, then $0.41/min | First 45 min included, then $0.27/min |
| **E-Bike** | $0.41/min on top of the unlock/plan, charged from the first minute | $0.27/min from the first minute, capped at $3.65 for rides of 45 minutes or less (system-wide from January 19, 2027) |

### Modeling Notes
* E-bike pricing: "Riding an ebike adds a per-minute fee on top of your single
  ride, Day Pass, or membership... whether you're within your 30 minutes or
  past it" (help center). Single-ride e-bikes are therefore modeled as
  $4.99 + $0.41/min. Day Pass holders skip the $4.99 unlock and pay
  $0.41/min ebikes (day passes are not modeled).
* The member classic overage rate is **$0.27/min per `plans/pricing.md`**; the
  official pricing page publishes no separate member overage rate (its only
  published classic overage is the $0.41/min single-ride rate).
* Annual members also receive **a set amount of free ebike minutes each
  year**; that perk is not modeled.
* **Ebike fare cap (modeled):** from **January 19, 2027** all member ebike
  rides of 45 minutes or less are capped at **$3.65** system-wide (per
  `plans/pricing.md`), replacing the interim rule that caps rides of 45
  minutes or less entering or exiting Manhattan at **$5.40**. The model
  applies the new cap because the Cost step projects future rides. The
  published rule caps only rides of 45 minutes or less, so longer rides pay
  the full $0.27/min with no cap carryover (a 46-minute ride costs more than
  a 45-minute one).
* Citi Bike bills **partial ebike minutes rounded up** to the next full minute;
  the model uses raw average durations instead.
* Citi Bike charges **no parking fees** (all bikes must be returned to a
  physical dock) and publishes **no per-ride tax** (modeled default 0%,
  configurable). `plans/pricing.md` notes local sales/rental taxes may be
  added at checkout, but no Citi Bike per-ride rate is published.
* Vehicle assets in ride history: `motivate_bike_classic_v2` (classic),
  `citi_bike_cosmo` (ebike).

## Washington, DC — Capital Bikeshare

Sources: https://capitalbikeshare.com/pricing and the Capital Bikeshare help
center ("Ride pricing", "How to lock an ebike"), verified 2026-12-27 against
captured ride receipts (single-ride breakdowns show $1 unlock + $0.15/min
classic and $1 + $0.35/min ebike).

### Plans & Passes
* **Single Ride:** $1 unlock + $0.15/min classic bike, or $1 unlock +
  $0.35/min ebike, charged from the first minute.
* **Day Pass:** $10/day — unlimited 45-minute classic rides within 24 hours;
  rides longer than 45 minutes cost $0.05/min. Free unlocks and $0.15/min
  ebikes.
* **30-Day Membership:** $25/month — same terms as the Day Pass.
* **Annual Membership:** $120/year — free unlocks, unlimited 45-minute classic
  rides (then $0.05/min), $0.15/min ebikes.
* **Capital Bikeshare for All:** $5/year for qualifying residents (longer
  covered classic ride time; monthly credit toward ebike fees).
* **University Membership:** $25/year for eligible students and staff.

### Ride & Unlock Rates

| Feature / Vehicle | Single Ride | Day Pass / 30-Day / Annual |
| :--- | :--- | :--- |
| **Unlock Fee** | $1.00 | Free |
| **Classic Bike** | $0.15/min from the first minute | 45 mins free, then $0.05/min |
| **E-Bike** | $0.35/min from the first minute (plus the $1 unlock) | $0.15/min from the first minute |

### Modeling Notes
* Included ride time covers classic bikes only: "per-minute ebike charges
  start as soon as you unlock" (help center). The modeled annual-member
  classic free window defaults to 45 minutes.
* Ebikes can be locked to public bike racks with the cable lock; **"a parking
  fee applies"** (help center), but the official pages do not publish the
  amount. `plans/pricing.md` lists **$3.00 non-member / $2.00 member**, waived
  for members near full stations, and the model uses those figures. Station
  docking is always free. The modeled parking-use share defaults to **0%**
  (no rack parking appears in the available DC captures) — set the share or
  switch the parking source to *observed* to apply the fee to imported rides.
* "Rides also include standard sales tax based on where you start your ride"
  (help center). Modeled default **6%** (the DC rate) on every modeled ride,
  configurable for Maryland (6%) or Virginia (5.3%) starts.
* Vehicle assets in ride history: `capital_bike_classic_v2` (classic),
  `cabi_cosmo` (ebike).
