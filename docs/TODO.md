# TODO

## UI
- [ ] Further UI tweaks (from user testing)
- [x] Browser-check light mode and phone width for the buoy setup, Files and Trash pages (2026-11-29)
- [x] Browser-check: remove venue, exclude a year, read-only mode, footer version (2026-11-29)
- [ ] Browser-check phone width (500 px) for the sample point and add venue pages (the other main pages were checked 2026-11-29) (#5)
- [ ] Browser-check: create a study, delete unused data, empty the trash (#5)
- [ ] Read-only mode still shows the New study form at `#/new` (#6)
- [ ] "Copy it to a new study" appears in UI text but no copy feature exists: add it or reword
- [ ] Show "N hours unavailable in YEAR" note on venue cards (archive gaps, e.g. 2016)

## Downloads
- [ ] Real run of downloads started from the app, including the buoy job and its buoy-centered HRRR download (only unit-tested) (#5)
- [ ] Retry absent hours once per run, not once per venue (halves the wait)
- [ ] Stop retrying a day after its first hours are missing on all mirrors

## Docs
- [ ] README: document editing (rename, years, windows, venues) and the stall watchdog
- [ ] Confirm whether UX plan Phase C has remaining scope

## Project
- [ ] CI: bump `actions/checkout` and `actions/setup-python` (Node 20 deprecation)
- [ ] Build the Docker image (never built; daemon was off; port is now 8123) (#5)
- [ ] Hosted read-only demo (none exists)
