# Foreground navigation and route weather

**Status:** implemented and tested locally with Playwright Chromium emulation; no physical-device or production test is claimed.

## Navigation

Both Flask map profiles share `static/live-navigation.js`. The selected route is recalculated from the browser's current GPS fix after permission is granted and the fix passes `/api/validate-location`. While the page remains in the foreground, `watchPosition` updates the directional marker, follows the map, computes remaining along-route distance, reports GPS accuracy, and provides geometry-based bend cues. Voice cues use the browser Speech Synthesis API when enabled. Screen Wake Lock is best effort and can be denied or released by the browser. ETA is shown only from a reported GPS speed; it is not a traffic-aware arrival prediction.

Off-route detection requires three consecutive accurate fixes outside `max(80 m, 2.5 × reported GPS accuracy)`. After a 30-second cooldown it requests one recalculation from the current fix. Poor accuracy, out-of-state fixes, permission denial, timeout, and route API failure are handled with separate in-app status. This prototype does not provide street-name instructions, background tracking guarantees, turn-lane guidance, traffic-aware ETA, or road-closure avoidance. Browser GPS points are sent to the Flask server only on navigation start and reroute; the feature does not persist them.

## Corridor weather

`POST /api/weather-route` accepts one to three already-calculated route geometries. It validates each complete line against the state polygon, samples at most 12 evenly spaced corridor locations (roughly 10 km spacing where route length permits), batches each route's points into one Open-Meteo request, and retains results in a bounded 10-minute in-process cache. A semaphore limits concurrent route-weather jobs. Coordinates are not written to disk by the weather module.

For each corridor sample, the response summarizes the current model time step, previous rolling 24-hour and 72-hour precipitation, next 24-hour forecast precipitation, preceding-hour rain totals, 15-minute visibility nearest the current provider timestamp, hourly visibility minima, temperature, and WMO condition codes. It includes provider/fetch timestamps, unavailable values, coverage count and model/source attribution. Precipitation is a model field, not a rain gauge. Visibility is gridded model data, not an on-road sensor reading. These point samples can miss local weather between them, and model output in steep terrain can be uncertain.

The current UI compares weather along the routes the routing engine already calculated. It does **not** run a weather-weighted graph search, convert rain to a landslide probability, or recommend a safer route. No locally justified rainfall trigger threshold or validated route-level weather cost is available, so introducing an arbitrary weather penalty would be misleading. Static AHP exposure remains separately identified as provisional.

The public Open-Meteo endpoint's free tier is for non-commercial use. Its data are CC BY 4.0 and require attribution; this project shows attribution in the result. Open-Meteo provides no warranty of availability or accuracy. Any commercial use requires authorization or an appropriate paid data arrangement. The implementation does not present the provider as an official warning service. See [Open-Meteo API documentation](https://open-meteo.com/en/docs) and [terms](https://open-meteo.com/en/terms).

## Official warnings and closures

IMD publishes district-wise warning, district nowcast, and rainfall API references, including `warnings_district_api.php` and `nowcast_district_api.php`. Its API documentation states that use follows IMD terms, identifies a nodal officer for organizational access questions, and notes public-IP whitelisting for several products. SafeYatra has not received those permissions or a service authorization, so it does not ingest, cache, infer, or display IMD alerts as if verified. The UI links directly to IMD's official Uttarakhand warning page. No verified current landslide event, road-blockage, or closure feed from IMD, USDMA, PWD, GSI, or district authorities is connected. Rainfall and historical susceptibility are never labeled an active landslide or closure.

An unsent request for permission and technical access is in [`requests/IMD_WARNING_API_ACCESS_DRAFT.md`](requests/IMD_WARNING_API_ACCESS_DRAFT.md). No request was sent automatically.

## Offline and Android packaging

While the active page remains loaded, its last route geometry and local-device saved data remain visible; new routing and weather calls require an internet connection. A weather request while offline explicitly reports that no prior weather is stored. OpenStreetMap tiles are not bulk-cached. Screen-locked/background GPS is not guaranteed by the PWA. A Capacitor package has not been produced: it needs a separate native build, Android SDK signing configuration, native location permission disclosures, and device validation. The browser implementation is not a substitute for an emergency navigation service.

## Local browser verification

`scripts/simulate_almora_uttarkashi_navigation.py` uses the real local OSM graph and real Nominatim search results, then injects Playwright GPS callbacks at actual route coordinates. It is an emulated journey, not physical travel. Its ignored raw result is `reports/private/almora_uttarkashi_navigation_simulation.json`; actual screen captures are under `reports/private/screenshots/`. Current run: see `reports/STATEWIDE_LOCAL_TEST_REPORT.md` for route distance, GPS progression, reroute, live weather provider response, mobile/tablet overflow and browser errors.
