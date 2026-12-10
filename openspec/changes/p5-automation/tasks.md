# Tasks

## 1. Machine

- [ ] 1.1 Check the machine has the repo, `uv`, Chromium and never sleeps
- [ ] 1.2 Build the Studio front end there

## 2. Service

- [ ] 2.1 Run `pad serve` as a kept-alive service
- [ ] 2.2 Check the Studio answers after a reboot

## 3. Jobs

- [x] 3.1 Add a daily API action
- [x] 3.2 Schedule the sync job with in-season and offseason cadences (files only: `deploy/com.xfriars.sync.plist`, `deploy/run-job.sh` picks the cadence by date, `POST /api/actions/sync?scope=moves`; not installed)
- [x] 3.3 Schedule the daily job (files only: `deploy/com.xfriars.daily.plist`, `deploy/run-job.sh daily`; not installed)
- [x] 3.4 Make failed and stale runs exit non-zero and show in the coverage panel

## 4. Access

- [ ] 4.1 Set up the SSH forward from the laptop (script ready: `deploy/studio-tunnel.sh`; needs the machine to try)
- [ ] 4.2 Copy a snapshot to the laptop for development (script ready: `deploy/pull-snapshot.sh`; needs the machine to try)
