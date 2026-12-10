# Tasks

## 1. Lenses

- [x] 1.1 Season review lens (detect/offseason.py `season_review`; tests/test_offseason.py)
- [x] 1.2 Acquisition lens (`offseason_acquisitions`)
- [x] 1.3 History lens, bounded by the coverage windows (`franchise_history`, `scope_for` window guard)

## 2. Studio

- [x] 2.1 Event ingest action (POST/GET /api/actions/events, under More on the Desk)
- [x] 2.2 Post metrics form (POST /api/board/cards/{id}/metrics, "How a post did" on Shipped)
- [ ] 2.3 Posting action, if phase 3 decides to build it

## 3. Docs

- [x] 3.1 Correct the README on manager data and park adjustment (README limits paragraph already corrected in d51cb37; checked against detect/manager_history.py and detect/park.py)
- [x] 3.2 Make the article base URL one setting (config.PAGES_BASE_URL is the only use, env PADRES_PAGES_BASE_URL; tests/test_config.py)
