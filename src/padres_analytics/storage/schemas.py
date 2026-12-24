"""Versioned DDL for padres-analytics DuckDB schemas.

Schemas evolve via additive migrations only. Every table carries
``ingested_at`` for provenance. SCHEMA_VERSION is bumped whenever DDL changes.
"""

from __future__ import annotations

import logging
import re

import duckdb

from padres_analytics.storage.history_tables import TABLES

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 52

DDL_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS schema_version (
        version  INTEGER NOT NULL,
        applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # Freshness guard — detectors refuse stale/partial inputs (§2.5)
    """
    CREATE TABLE IF NOT EXISTS ingest_runs (
        run_id       VARCHAR PRIMARY KEY,
        source       VARCHAR NOT NULL,
        started_at   TIMESTAMP,
        finished_at  TIMESTAMP,
        complete     BOOLEAN DEFAULT FALSE,
        rows_written INTEGER,
        note         VARCHAR
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS stat_candidates (
        candidate_id      VARCHAR PRIMARY KEY,
        detector          VARCHAR NOT NULL,
        subject           VARCHAR,
        as_of             DATE NOT NULL,
        category          VARCHAR,
        payload_kind      VARCHAR NOT NULL,
        facts_json        JSON NOT NULL,
        provenance_json   JSON NOT NULL,
        coverage_window   VARCHAR NOT NULL,
        claim_scope       VARCHAR NOT NULL,
        novelty_score     DOUBLE NOT NULL,
        novelty_components JSON,
        status            VARCHAR DEFAULT 'new',
        ingested_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidates_status
        ON stat_candidates(status)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidates_detector
        ON stat_candidates(detector)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_candidates_as_of
        ON stat_candidates(as_of)
    """,
    """
    CREATE TABLE IF NOT EXISTS tweet_drafts (
        draft_id             VARCHAR PRIMARY KEY,
        candidate_id         VARCHAR REFERENCES stat_candidates(candidate_id),
        draft_kind           VARCHAR DEFAULT 'feed',
        thread_id            VARCHAR,
        thread_order         INTEGER,
        reply_to_url         VARCHAR,
        text                 VARCHAR NOT NULL,
        media_path           VARCHAR,
        is_projection        BOOLEAN DEFAULT FALSE,
        model                VARCHAR,
        source               VARCHAR DEFAULT 'skill',
        interesting_judgment VARCHAR,
        verification_json    JSON,
        status               VARCHAR DEFAULT 'pending',
        created_at           TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        posted_tweet_id      VARCHAR,
        posted_at            TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS post_metrics (
        posted_tweet_id     VARCHAR,
        captured_at         TIMESTAMP,
        impressions         INTEGER,
        likes               INTEGER,
        reposts             INTEGER,
        replies             INTEGER,
        bookmarks           INTEGER,
        follows_attributed  INTEGER,
        PRIMARY KEY (posted_tweet_id, captured_at)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS predictions (
        prediction_id VARCHAR PRIMARY KEY,
        draft_id      VARCHAR,
        claim         VARCHAR NOT NULL,
        posted_at     TIMESTAMP,
        resolves_by   DATE,
        outcome       VARCHAR DEFAULT 'open'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS corrections (
        correction_id       VARCHAR PRIMARY KEY,
        original_tweet_id   VARCHAR,
        what_was_wrong      VARCHAR,
        root_cause          VARCHAR,
        corrected_at        TIMESTAMP
    )
    """,
    # ── Phase 2: current-season ingest tables ──────────────────────────────
    """
    CREATE TABLE IF NOT EXISTS game_schedule (
        game_pk       INTEGER PRIMARY KEY,
        season        INTEGER NOT NULL,
        game_date     DATE NOT NULL,
        game_type     VARCHAR DEFAULT 'R',
        status        VARCHAR,
        home_team_id  INTEGER,
        away_team_id  INTEGER,
        home_team_abbr VARCHAR,
        away_team_abbr VARCHAR,
        venue_id      INTEGER,
        venue_name    VARCHAR,
        home_score    INTEGER,
        away_score    INTEGER,
        ingested_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS game_box (
        game_pk       INTEGER PRIMARY KEY,
        game_date     DATE NOT NULL,
        home_team_id  INTEGER,
        away_team_id  INTEGER,
        home_score    INTEGER,
        away_score    INTEGER,
        innings       INTEGER,
        winning_pitcher_id   INTEGER,
        losing_pitcher_id    INTEGER,
        save_pitcher_id      INTEGER,
        ingested_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS player_game_logs (
        game_pk       INTEGER NOT NULL,
        player_id     INTEGER NOT NULL,
        team_id       INTEGER NOT NULL,
        game_date     DATE NOT NULL,
        group_type    VARCHAR NOT NULL,
        stats_json    JSON NOT NULL,
        ingested_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (game_pk, player_id, group_type)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS player_season_stats (
        player_id     INTEGER NOT NULL,
        season        INTEGER NOT NULL,
        team_id       INTEGER NOT NULL,
        group_type    VARCHAR NOT NULL,
        stats_json    JSON NOT NULL,
        player_name   VARCHAR,
        team_abbr     VARCHAR,
        ingested_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (player_id, season, team_id, group_type)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_player_season_stats_team
        ON player_season_stats(team_id, season)
    """,
    """
    CREATE TABLE IF NOT EXISTS mlb_leaders (
        season            INTEGER NOT NULL,
        stat_group        VARCHAR NOT NULL,
        stat_type         VARCHAR NOT NULL,
        rank              INTEGER NOT NULL,
        player_id         INTEGER NOT NULL,
        player_name       VARCHAR,
        team_id           INTEGER,
        team_abbr         VARCHAR,
        value             VARCHAR NOT NULL,
        fetched_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (season, stat_type, rank, player_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_mlb_leaders_stat
        ON mlb_leaders(season, stat_type)
    """,
    # ── Statcast tables (pulled from Baseball Savant via pybaseball) ──────────
    """
    CREATE TABLE IF NOT EXISTS statcast_batter_percentile_ranks (
        player_id         INTEGER NOT NULL,
        player_name       VARCHAR NOT NULL,
        year              INTEGER NOT NULL,
        xwoba             DOUBLE,
        xba               DOUBLE,
        xslg              DOUBLE,
        xiso              DOUBLE,
        xobp              DOUBLE,
        brl               DOUBLE,
        brl_percent       DOUBLE,
        exit_velocity     DOUBLE,
        max_ev            DOUBLE,
        hard_hit_percent  DOUBLE,
        k_percent         DOUBLE,
        bb_percent        DOUBLE,
        whiff_percent     DOUBLE,
        chase_percent     DOUBLE,
        arm_strength      DOUBLE,
        sprint_speed      DOUBLE,
        oaa               DOUBLE,
        bat_speed         DOUBLE,
        squared_up_rate   DOUBLE,
        swing_length      DOUBLE,
        ingested_at       TIMESTAMP,
        PRIMARY KEY (player_id, year)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS statcast_batting_expected (
        player_id   INTEGER NOT NULL,
        player_name VARCHAR NOT NULL,
        year        INTEGER NOT NULL,
        pa          INTEGER,
        bip         INTEGER,
        ba          DOUBLE,
        est_ba      DOUBLE,
        slg         DOUBLE,
        est_slg     DOUBLE,
        woba        DOUBLE,
        est_woba    DOUBLE,
        ingested_at TIMESTAMP,
        PRIMARY KEY (player_id, year)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS statcast_sprint_speed (
        player_id        INTEGER NOT NULL,
        player_name      VARCHAR NOT NULL,
        year             INTEGER NOT NULL,
        sprint_speed     DOUBLE,
        competitive_runs INTEGER,
        ingested_at      TIMESTAMP,
        PRIMARY KEY (player_id, year)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS statcast_batter_exitvelo_barrels (
        player_id     INTEGER NOT NULL,
        player_name   VARCHAR NOT NULL,
        year          INTEGER NOT NULL,
        attempts      INTEGER,
        avg_hit_speed DOUBLE,
        max_hit_speed DOUBLE,
        barrels       INTEGER,
        brl_percent   DOUBLE,
        ingested_at   TIMESTAMP,
        PRIMARY KEY (player_id, year)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS statcast_batted_balls (
        player_id        INTEGER NOT NULL,
        player_name      VARCHAR,
        season           INTEGER NOT NULL,
        game_type        VARCHAR,
        game_date        DATE,
        game_pk          INTEGER NOT NULL,
        at_bat_number    INTEGER NOT NULL,
        pitch_number     INTEGER NOT NULL,
        events           VARCHAR,
        bb_type          VARCHAR,
        description      VARCHAR,
        stand            VARCHAR,
        p_throws         VARCHAR,
        hc_x             DOUBLE,
        hc_y             DOUBLE,
        plate_x          DOUBLE,
        plate_z          DOUBLE,
        launch_speed     DOUBLE,
        launch_angle     DOUBLE,
        launch_speed_angle INTEGER,
        hit_distance_sc  DOUBLE,
        estimated_woba   DOUBLE,
        ingested_at      TIMESTAMP,
        PRIMARY KEY (player_id, game_pk, at_bat_number, pitch_number)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_sc_battedballs_player_season
        ON statcast_batted_balls(player_id, season)
    """,
    """
    CREATE TABLE IF NOT EXISTS statcast_pitches (
        pitcher_id       INTEGER NOT NULL,
        pitcher_name     VARCHAR,
        season           INTEGER NOT NULL,
        game_type        VARCHAR,
        game_date        DATE,
        game_pk          INTEGER NOT NULL,
        at_bat_number    INTEGER NOT NULL,
        pitch_number     INTEGER NOT NULL,
        pitch_type       VARCHAR,
        release_speed    DOUBLE,
        pfx_x            DOUBLE,
        pfx_z            DOUBLE,
        plate_x          DOUBLE,
        plate_z          DOUBLE,
        sz_top           DOUBLE,
        sz_bot           DOUBLE,
        release_pos_x    DOUBLE,
        release_pos_z    DOUBLE,
        description      VARCHAR,
        stand            VARCHAR,
        p_throws         VARCHAR,
        ingested_at      TIMESTAMP,
        PRIMARY KEY (pitcher_id, game_pk, at_bat_number, pitch_number)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_sc_pitches_pitcher_season
        ON statcast_pitches(pitcher_id, season)
    """,
    # League pitcher sample: one aggregate row per pitcher-season, never raw
    # pitches. Kept out of statcast_pitches so every Padres-scoped pitch query
    # stays Padres-only; the sample exists only to rank a pitcher against others.
    """
    CREATE TABLE IF NOT EXISTS league_pitcher_sample (
        pitcher_id   INTEGER NOT NULL,
        pitcher_name VARCHAR,
        season       INTEGER NOT NULL,
        pitches      INTEGER,
        fb_pitches   INTEGER,
        fb_velo      DOUBLE,
        swings       INTEGER,
        whiffs       INTEGER,
        ingested_at  TIMESTAMP,
        PRIMARY KEY (pitcher_id, season)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pitch_league_percentiles (
        season       INTEGER NOT NULL,
        pitcher_id   INTEGER NOT NULL,
        pitcher_name VARCHAR,
        metric       VARCHAR NOT NULL,
        value        DOUBLE,
        sample_n     INTEGER,
        percentile   DOUBLE,
        population   INTEGER,
        is_padre     BOOLEAN,
        computed_at  TIMESTAMP,
        PRIMARY KEY (season, pitcher_id, metric)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS statcast_batter_pitches (
        batter_id        INTEGER NOT NULL,
        batter_name      VARCHAR,
        season           INTEGER NOT NULL,
        game_type        VARCHAR,
        game_date        DATE,
        game_pk          INTEGER NOT NULL,
        at_bat_number    INTEGER NOT NULL,
        pitch_number     INTEGER NOT NULL,
        pitch_type       VARCHAR,
        plate_x          DOUBLE,
        plate_z          DOUBLE,
        sz_top           DOUBLE,
        sz_bot           DOUBLE,
        zone             INTEGER,
        description      VARCHAR,
        type             VARCHAR,
        delta_run_exp    DOUBLE,
        bat_speed        DOUBLE,
        swing_length     DOUBLE,
        estimated_woba   DOUBLE,
        stand            VARCHAR,
        p_throws         VARCHAR,
        ingested_at      TIMESTAMP,
        PRIMARY KEY (batter_id, game_pk, at_bat_number, pitch_number)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_sc_batterpitches_batter_season
        ON statcast_batter_pitches(batter_id, season)
    """,
    # Live (in-game) pitches from the GUMBO feed. UNOFFICIAL + preliminary:
    # pitch types are auto-classified and velo is revised after the game. Keyed
    # per game_pk; never aggregate this into the season/skill tables.
    """
    CREATE TABLE IF NOT EXISTS live_pitches (
        game_pk        INTEGER NOT NULL,
        at_bat_index   INTEGER NOT NULL,
        pitch_number   INTEGER NOT NULL,
        inning         INTEGER,
        half           VARCHAR,
        pitcher_id     INTEGER,
        pitcher        VARCHAR,
        batter_id      INTEGER,
        batter         VARCHAR,
        pitch_type     VARCHAR,
        pitch_code     VARCHAR,
        velo           DOUBLE,
        result         VARCHAR,
        is_swing       BOOLEAN,
        is_whiff       BOOLEAN,
        in_play        BOOLEAN,
        balls          INTEGER,
        strikes        INTEGER,
        updated_at     TIMESTAMP,
        PRIMARY KEY (game_pk, at_bat_index, pitch_number)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_live_pitches_game_pitcher
        ON live_pitches(game_pk, pitcher_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_sc_percentile_year
        ON statcast_batter_percentile_ranks(year)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_sc_expected_year
        ON statcast_batting_expected(year)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_sc_sprint_year
        ON statcast_sprint_speed(year)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_sc_barrels_year
        ON statcast_batter_exitvelo_barrels(year)
    """,
    # The Board — where Claude-generated cards and scout leads land for review.
    """
    CREATE TABLE IF NOT EXISTS board_cards (
        card_id      VARCHAR PRIMARY KEY,
        kind         VARCHAR NOT NULL,
        angle_key    VARCHAR,
        subject      VARCHAR,
        title        VARCHAR,
        headline     VARCHAR,
        rank_note    VARCHAR,
        confidence   VARCHAR,
        reconciled   BOOLEAN,
        source       VARCHAR,
        image_path   VARCHAR NOT NULL,
        caption      VARCHAR,
        status       VARCHAR DEFAULT 'new',
        created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        facts_hash   VARCHAR
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS board_leads (
        lead_id      VARCHAR PRIMARY KEY,
        subject      VARCHAR,
        kind         VARCHAR,
        headline     VARCHAR NOT NULL,
        explore      VARCHAR,
        interest     DOUBLE,
        status       VARCHAR DEFAULT 'new',
        created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # LLM-proposed hypotheses awaiting a scan (the "generate" front of discovery).
    """
    CREATE TABLE IF NOT EXISTS hypothesis_queue (
        spec_hash    VARCHAR PRIMARY KEY,
        spec_json    JSON NOT NULL,
        rationale    VARCHAR,
        as_of        DATE NOT NULL,
        status       VARCHAR DEFAULT 'pending',
        created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # Explored-space ledger — every scanned hypothesis records a terminal outcome
    # (invalid | no_data | below_gate | emitted | unsupported_window). Fed back
    # into the context pack so the LLM stops returning to the same well.
    """
    CREATE TABLE IF NOT EXISTS hypothesis_log (
        log_id       VARCHAR PRIMARY KEY,
        spec_hash    VARCHAR NOT NULL,
        metric_id    VARCHAR,
        rationale    VARCHAR,
        as_of        DATE NOT NULL,
        outcome      VARCHAR NOT NULL,
        max_rarity   DOUBLE,
        candidate_id VARCHAR,
        reason       VARCHAR,
        created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # Learned editorial priors — a stateless snapshot recomputed by `pad learn run`
    # from Board verdicts, Studio rejections, referee outcomes and prediction
    # grades. Consumers read the latest run; the history is the audit trail.
    """
    CREATE TABLE IF NOT EXISTS learned_priors (
        prior_id     VARCHAR PRIMARY KEY,
        run_id       VARCHAR NOT NULL,
        kind         VARCHAR NOT NULL,
        feature      VARCHAR NOT NULL,
        n_pos        DOUBLE,
        n_total      DOUBLE,
        multiplier   DOUBLE NOT NULL,
        computed_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS learning_runs (
        run_id       VARCHAR PRIMARY KEY,
        as_of        DATE NOT NULL,
        observations INTEGER,
        summary_json JSON,
        created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lab_events (
        kind VARCHAR NOT NULL,
        item VARCHAR NOT NULL,
        revision INTEGER NOT NULL,
        recorded_at TIMESTAMPTZ NOT NULL DEFAULT current_timestamp,
        digest VARCHAR UNIQUE NOT NULL,
        payload JSON NOT NULL,
        PRIMARY KEY (kind, item, revision)
    )
    """,
    # Frozen study dossiers — the decomposition record a deep dive is written
    # over. dossier_json is the digit-audit corpus for any narrative that cites
    # it, exactly as facts_json is for a card.
    """
    CREATE TABLE IF NOT EXISTS study_dossiers (
        study_id     VARCHAR PRIMARY KEY,
        candidate_id VARCHAR,
        subject_id   INTEGER NOT NULL,
        subject_name VARCHAR,
        tree         VARCHAR NOT NULL,
        as_of        DATE NOT NULL,
        digest       VARCHAR NOT NULL,
        dossier_json JSON NOT NULL,
        status       VARCHAR DEFAULT 'new',
        created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # Dated evidence manifest for private decision records. Append-only: the
    # same evidence_id with a new sha256 is a correction, never an overwrite.
    """
    CREATE TABLE IF NOT EXISTS evidence_manifest (
        evidence_id      VARCHAR NOT NULL,
        sha256           VARCHAR NOT NULL,
        known_at         VARCHAR NOT NULL,
        through          VARCHAR NOT NULL,
        valid_until      VARCHAR NOT NULL,
        status           VARCHAR NOT NULL,
        first_registered TIMESTAMPTZ NOT NULL DEFAULT current_timestamp,
        PRIMARY KEY (evidence_id, sha256)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS decision_dependencies (
        case_id     VARCHAR NOT NULL,
        revision    INTEGER NOT NULL,
        evidence_id VARCHAR NOT NULL,
        sha256      VARCHAR NOT NULL,
        PRIMARY KEY (case_id, revision, evidence_id)
    )
    """,
    # Private research worker queue. Money is DECIMAL; the ledger is append-only.
    """
    CREATE TABLE IF NOT EXISTS research_jobs (
        job_id          VARCHAR PRIMARY KEY,
        idempotency_key VARCHAR UNIQUE NOT NULL,
        kind            VARCHAR NOT NULL,
        packet_json     VARCHAR NOT NULL,
        packet_sha256   VARCHAR NOT NULL,
        template_version VARCHAR NOT NULL,
        deadline        TIMESTAMP NOT NULL,
        state           VARCHAR NOT NULL,
        attempts        INTEGER NOT NULL DEFAULT 0,
        lease_owner     VARCHAR,
        lease_expires   TIMESTAMP,
        dispatched_at   TIMESTAMP,
        reserved_usd    DECIMAL(12,4) NOT NULL DEFAULT 0,
        settled_usd     DECIMAL(12,4),
        last_error      VARCHAR,
        created_at      TIMESTAMP NOT NULL,
        updated_at      TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS research_ledger (
        entry_id VARCHAR PRIMARY KEY,
        job_id   VARCHAR NOT NULL,
        kind     VARCHAR NOT NULL,
        usd      DECIMAL(12,4) NOT NULL,
        recorded_at TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS research_state (
        key   VARCHAR PRIMARY KEY,
        value VARCHAR NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS research_deliveries (
        job_id        VARCHAR NOT NULL,
        attempt       INTEGER NOT NULL,
        result_sha256 VARCHAR NOT NULL,
        outcome_json  VARCHAR NOT NULL,
        PRIMARY KEY (job_id, attempt, result_sha256)
    )
    """,
    # Held-out outcomes behind a read-once scoring call. Payload never leaves
    # through a report; scoring_attempts logs every look, including refusals.
    """
    CREATE TABLE IF NOT EXISTS sealed_outcomes (
        exam_id   VARCHAR PRIMARY KEY,
        sha256    VARCHAR NOT NULL,
        payload   JSON NOT NULL,
        sealed_at TIMESTAMPTZ NOT NULL DEFAULT current_timestamp
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS scoring_attempts (
        exam_id    VARCHAR NOT NULL,
        attempt_no INTEGER NOT NULL,
        at_time    TIMESTAMPTZ NOT NULL DEFAULT current_timestamp,
        result     VARCHAR NOT NULL,
        PRIMARY KEY (exam_id, attempt_no)
    )
    """,
    # Append-only roster captures. team_rosters is replaced in place and keeps no
    # history; a live packet needs a roster that was captured before the games.
    """
    CREATE TABLE IF NOT EXISTS roster_snapshots (
        snapshot_id  VARCHAR PRIMARY KEY,
        team_id      INTEGER NOT NULL,
        season       INTEGER NOT NULL,
        roster_type  VARCHAR NOT NULL,
        captured_at  TIMESTAMP NOT NULL,
        source       VARCHAR NOT NULL,
        player_count INTEGER NOT NULL,
        sha256       VARCHAR NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS roster_snapshot_players (
        snapshot_id   VARCHAR NOT NULL,
        player_id     INTEGER NOT NULL,
        player_name   VARCHAR,
        position_code VARCHAR,
        position_name VARCHAR,
        status        VARCHAR,
        jersey_number VARCHAR,
        PRIMARY KEY (snapshot_id, player_id)
    )
    """,
    # Dated, append-only copies of the Trade Lab's contract, payroll, prospect and draft
    # tables. observed_on is when the source last held the row, never earlier, so a
    # present-day download cannot stand in for what was known on a past date.
    """
    CREATE TABLE IF NOT EXISTS rights_imports (
        import_id    VARCHAR PRIMARY KEY,
        imported_at  TIMESTAMP NOT NULL,
        source_path  VARCHAR NOT NULL,
        table_counts VARCHAR NOT NULL,
        table_hashes VARCHAR NOT NULL,
        rejected     VARCHAR NOT NULL,
        payroll_ratios VARCHAR NOT NULL,
        spans        VARCHAR NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS contract_years (
        import_id VARCHAR NOT NULL,
        source VARCHAR NOT NULL,
        team_bref VARCHAR NOT NULL,
        player_id INTEGER NOT NULL,
        season INTEGER NOT NULL,
        kind VARCHAR NOT NULL,
        amount BIGINT,
        option_type VARCHAR,
        option_value BIGINT,
        status_if_declined VARCHAR,
        contract_years_n INTEGER,
        aav BIGINT,
        free_agent_year INTEGER,
        observed_on DATE NOT NULL,
        PRIMARY KEY (import_id, source, team_bref, player_id, season, kind, observed_on)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS team_payroll (
        import_id VARCHAR NOT NULL,
        team_bref VARCHAR NOT NULL,
        season INTEGER NOT NULL,
        active_payroll BIGINT,
        dead_money BIGINT,
        injured_payroll BIGINT,
        total_payroll BIGINT,
        observed_on DATE NOT NULL,
        PRIMARY KEY (import_id, team_bref, season)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS prospect_evaluations (
        import_id VARCHAR NOT NULL,
        rank_year INTEGER NOT NULL,
        rank INTEGER NOT NULL,
        player_name VARCHAR NOT NULL,
        fangraphs_player_id VARCHAR,
        org VARCHAR,
        position VARCHAR,
        fv INTEGER,
        risk VARCHAR,
        eta INTEGER,
        observed_on DATE NOT NULL,
        PRIMARY KEY (import_id, rank_year, rank, player_name)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS draft_signings (
        import_id VARCHAR NOT NULL,
        draft_year INTEGER NOT NULL,
        pick_round VARCHAR NOT NULL,
        pick_number INTEGER NOT NULL,
        player_name VARCHAR NOT NULL,
        player_id INTEGER,
        signing_bonus BIGINT,
        team_id INTEGER,
        observed_on DATE NOT NULL,
        PRIMARY KEY (import_id, draft_year, pick_round, pick_number, player_name)
    )
    """,
    # No importer writes here and nothing infers a value: a missing row means unknown.
    """
    CREATE TABLE IF NOT EXISTS consent_terms (
        player_id   INTEGER NOT NULL,
        term_kind   VARCHAR NOT NULL,
        state       VARCHAR NOT NULL,
        source      VARCHAR NOT NULL,
        recorded_at TIMESTAMP NOT NULL,
        PRIMARY KEY (player_id, term_kind, recorded_at)
    )
    """,
    # League transaction legs, immutable. A corrected leg is a new row with a new hash.
    # first_observed_at is when this lab first held the row; lag_days is how late that was.
    """
    CREATE TABLE IF NOT EXISTS transaction_legs (
        transaction_id INTEGER NOT NULL,
        leg_index INTEGER NOT NULL,
        payload_sha256 VARCHAR NOT NULL,
        txn_date DATE,
        effective_date DATE,
        resolution_date DATE,
        type_code VARCHAR,
        type_desc VARCHAR,
        description VARCHAR,
        from_team_id INTEGER,
        to_team_id INTEGER,
        player_id INTEGER,
        player_name VARCHAR,
        first_observed_at TIMESTAMP NOT NULL,
        observed_via VARCHAR NOT NULL,
        lag_days INTEGER,
        PRIMARY KEY (transaction_id, leg_index, payload_sha256)
    )
    """,
    # Only what a version row cannot say: restated (back to an earlier version) or withdrawn.
    """
    CREATE TABLE IF NOT EXISTS transaction_leg_events (
        seq BIGINT PRIMARY KEY,
        transaction_id INTEGER NOT NULL,
        leg_index INTEGER NOT NULL,
        payload_sha256 VARCHAR NOT NULL,
        observed_at TIMESTAMP NOT NULL,
        event VARCHAR NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS transaction_loads (
        load_id VARCHAR PRIMARY KEY,
        kind VARCHAR NOT NULL,
        start_date DATE NOT NULL,
        end_date DATE NOT NULL,
        fetched_at TIMESTAMP NOT NULL,
        row_count INTEGER NOT NULL,
        new_count INTEGER NOT NULL,
        changed_count INTEGER NOT NULL,
        status VARCHAR NOT NULL,
        source VARCHAR NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lab_questions (
        question_id VARCHAR NOT NULL, revision INTEGER NOT NULL, state VARCHAR NOT NULL,
        decision VARCHAR NOT NULL, intervention VARCHAR NOT NULL, comparison VARCHAR NOT NULL,
        population VARCHAR NOT NULL, outcome VARCHAR NOT NULL, horizon VARCHAR NOT NULL,
        disconfirming_result VARCHAR NOT NULL, simpler_explanation VARCHAR NOT NULL,
        decision_changing_fact VARCHAR NOT NULL,
        prior_belief VARCHAR, competing_explanation VARCHAR, cohort VARCHAR, as_of DATE,
        evidence_ids VARCHAR[], code_revision VARCHAR, forecast VARCHAR,
        observed_outcome VARCHAR, uncertainty VARCHAR, verdict VARCHAR, lesson VARCHAR,
        owner VARCHAR, revisit_trigger VARCHAR, supersedes VARCHAR,
        registered_design VARCHAR, blocked_reason VARCHAR,
        kind VARCHAR, decision_by TIMESTAMP, expires_on DATE, revisit_on DATE,
        est_cost DOUBLE, est_days INTEGER, reversal_plausible BOOLEAN, is_long BOOLEAN,
        prohibited_source BOOLEAN, player_ids INTEGER[], club_ids INTEGER[],
        mechanisms VARCHAR[], recorded_at TIMESTAMP NOT NULL,
        effect_bar DOUBLE,
        PRIMARY KEY (question_id, revision)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lab_power_rehearsals (
        rehearsal_id VARCHAR PRIMARY KEY, question_id VARCHAR NOT NULL,
        recorded_at TIMESTAMP NOT NULL, plan_sha256 VARCHAR NOT NULL,
        parameters VARCHAR NOT NULL, detectable_effect_points DOUBLE NOT NULL,
        pa_weighted_detectable_effect_points DOUBLE NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lab_question_aliases (
        question_id VARCHAR NOT NULL, phrasing VARCHAR NOT NULL, recorded_at TIMESTAMP NOT NULL,
        PRIMARY KEY (question_id, phrasing)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lab_queue_log (
        run_at TIMESTAMP NOT NULL, question_id VARCHAR NOT NULL, revision INTEGER NOT NULL,
        rank INTEGER, reason VARCHAR NOT NULL, detail VARCHAR
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lab_decisions (
        decision_id VARCHAR NOT NULL, revision INTEGER NOT NULL, previous_digest VARCHAR,
        digest VARCHAR NOT NULL, status VARCHAR NOT NULL, reason VARCHAR, detail VARCHAR,
        question_id VARCHAR NOT NULL, cutoff VARCHAR, forecast VARCHAR, verdict VARCHAR,
        resolution VARCHAR, evidence_shas VARCHAR, input_sha256 VARCHAR,
        recorded_at TIMESTAMP NOT NULL,
        PRIMARY KEY (decision_id, revision)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lab_decision_links (
        decision_id VARCHAR NOT NULL, kind VARCHAR NOT NULL, ref VARCHAR NOT NULL,
        recorded_at TIMESTAMP NOT NULL,
        PRIMARY KEY (decision_id, kind, ref)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lab_scored (
        set_id VARCHAR NOT NULL, method VARCHAR NOT NULL, subject VARCHAR NOT NULL,
        as_of DATE NOT NULL, grp VARCHAR, predicted DOUBLE NOT NULL, lo DOUBLE, hi DOUBLE,
        observed DOUBLE NOT NULL, recorded_at TIMESTAMP NOT NULL,
        PRIMARY KEY (set_id, method, subject, as_of)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lab_agent_runs (
        run_id VARCHAR PRIMARY KEY, arm VARCHAR NOT NULL, packet_id VARCHAR NOT NULL,
        accepted BOOLEAN NOT NULL, novel_findings INTEGER NOT NULL,
        errors_introduced INTEGER NOT NULL, errors_caught INTEGER NOT NULL,
        decisions_changed INTEGER NOT NULL, elapsed_s DOUBLE NOT NULL, cost_usd DOUBLE NOT NULL,
        blind BOOLEAN NOT NULL, recorded_at TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lab_journalism (
        item_id VARCHAR PRIMARY KEY, kind VARCHAR NOT NULL, ref VARCHAR, passed BOOLEAN,
        recorded_at TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lab_changes (
        change_id VARCHAR NOT NULL, revision INTEGER NOT NULL, reason VARCHAR,
        incumbent VARCHAR NOT NULL, candidate VARCHAR NOT NULL, input_snapshot VARCHAR NOT NULL,
        horizon VARCHAR NOT NULL, min_improvement DOUBLE NOT NULL,
        max_subgroup_degradation DOUBLE NOT NULL, calibration_limit DOUBLE NOT NULL,
        nominal_coverage DOUBLE NOT NULL, rollback_rule VARCHAR NOT NULL,
        set_id VARCHAR NOT NULL, frozen_at TIMESTAMP NOT NULL,
        PRIMARY KEY (change_id, revision)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lab_change_gates (
        change_id VARCHAR NOT NULL, gate VARCHAR NOT NULL, ok BOOLEAN NOT NULL,
        evidence VARCHAR NOT NULL, recorded_at TIMESTAMP NOT NULL,
        PRIMARY KEY (change_id, gate, recorded_at)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lab_releases (
        release_id VARCHAR PRIMARY KEY, study_id VARCHAR NOT NULL, recorded_at TIMESTAMP NOT NULL,
        verdict VARCHAR NOT NULL, requires VARCHAR NOT NULL, statuses VARCHAR NOT NULL,
        capabilities VARCHAR NOT NULL, counts VARCHAR NOT NULL, excluded VARCHAR NOT NULL,
        problems VARCHAR NOT NULL, trade_lab_version VARCHAR
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lab_release_exceptions (
        study_id VARCHAR NOT NULL, source VARCHAR NOT NULL, source_id VARCHAR NOT NULL,
        reason VARCHAR NOT NULL, accepted_by VARCHAR NOT NULL, recorded_at TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lab_restore_rehearsals (
        rehearsal_id VARCHAR PRIMARY KEY, recorded_at TIMESTAMP NOT NULL,
        backup_dir VARCHAR NOT NULL, tables INTEGER NOT NULL, row_count BIGINT NOT NULL,
        seconds DOUBLE NOT NULL, verdict VARCHAR NOT NULL, problems VARCHAR NOT NULL,
        manifest_sha256 VARCHAR NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS availability_freezes (
        game_date DATE NOT NULL,
        club_id INTEGER NOT NULL,
        player_id INTEGER NOT NULL,
        state VARCHAR NOT NULL,
        reason VARCHAR NOT NULL,
        source VARCHAR,
        source_observed_at TIMESTAMP,
        cutoff TIMESTAMP NOT NULL,
        role VARCHAR,
        pitches_d1 INTEGER,
        pitches_d2 INTEGER,
        pitches_d3 INTEGER,
        appearances_7d INTEGER,
        pitches_7d INTEGER,
        days_rest INTEGER,
        frozen_at TIMESTAMP NOT NULL,
        PRIMARY KEY (game_date, club_id, player_id, frozen_at)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS milb_clubs (
        season INTEGER NOT NULL, team_id INTEGER NOT NULL, name VARCHAR,
        sport_id INTEGER NOT NULL, level VARCHAR, league_id INTEGER, league_name VARCHAR,
        parent_org_id INTEGER, affiliated BOOLEAN NOT NULL, reason VARCHAR,
        first_observed_at TIMESTAMP NOT NULL,
        PRIMARY KEY (season, team_id, parent_org_id, sport_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS milb_hitting_days (
        game_date DATE NOT NULL, player_id INTEGER NOT NULL, team_id INTEGER NOT NULL,
        sport_id INTEGER NOT NULL, season INTEGER NOT NULL,
        games INTEGER, pa INTEGER, ab INTEGER, runs INTEGER, hits INTEGER, doubles
        INTEGER, triples INTEGER, hr INTEGER, rbi INTEGER, bb INTEGER, so INTEGER, hbp
        INTEGER, sf INTEGER, sh INTEGER, sb INTEGER, cs INTEGER, gdp INTEGER,
        payload_sha256 VARCHAR NOT NULL, first_observed_at TIMESTAMP NOT NULL,
        observed_via VARCHAR NOT NULL, lag_days INTEGER,
        PRIMARY KEY (game_date, player_id, team_id, payload_sha256)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS milb_pitching_days (
        game_date DATE NOT NULL, player_id INTEGER NOT NULL, team_id INTEGER NOT NULL,
        sport_id INTEGER NOT NULL, season INTEGER NOT NULL,
        games INTEGER, gs INTEGER, outs INTEGER, ip_outs INTEGER, bf INTEGER, hits
        INTEGER, runs INTEGER, er INTEGER, hr INTEGER, bb INTEGER, so INTEGER, hbp
        INTEGER, wins INTEGER, losses INTEGER, saves INTEGER, holds INTEGER, bs INTEGER,
        gf INTEGER, ir INTEGER, irs INTEGER, pitches INTEGER,
        payload_sha256 VARCHAR NOT NULL, first_observed_at TIMESTAMP NOT NULL,
        observed_via VARCHAR NOT NULL, lag_days INTEGER,
        PRIMARY KEY (game_date, player_id, team_id, payload_sha256)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS milb_loads (
        load_id VARCHAR PRIMARY KEY, season INTEGER NOT NULL, game_date DATE NOT NULL,
        sport_id INTEGER NOT NULL, grp VARCHAR NOT NULL, fetched_at TIMESTAMP NOT NULL,
        row_count INTEGER NOT NULL, kept_count INTEGER NOT NULL, dropped_count INTEGER NOT NULL,
        new_count INTEGER NOT NULL, changed_count INTEGER NOT NULL, status VARCHAR NOT NULL
    )
    """,
    # Savant's per-day stance averages, inches and degrees. stance_angle is negative when open.
    """
    CREATE TABLE IF NOT EXISTS batting_stance_daily (
        game_date DATE NOT NULL, player_id INTEGER NOT NULL, bat_side VARCHAR NOT NULL,
        season INTEGER NOT NULL, player_name VARCHAR,
        batter_y_position DOUBLE, batter_x_position DOUBLE, foot_sep DOUBLE,
        stance_angle DOUBLE, intercept_y_vs_batter DOUBLE, intercept_y_vs_plate DOUBLE,
        ingested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (game_date, player_id, bat_side)
    )
    """,
    # Savant's per-day arm angle and body position, feet and degrees. _rel: from body center.
    """
    CREATE TABLE IF NOT EXISTS pitcher_body_daily (
        game_date DATE NOT NULL, player_id INTEGER NOT NULL, pitch_hand VARCHAR NOT NULL,
        season INTEGER NOT NULL, player_name VARCHAR, pitches INTEGER,
        arm_angle DOUBLE, release_ball_x_rel DOUBLE, release_ball_z DOUBLE,
        shoulder_x_rel DOUBLE, shoulder_z DOUBLE,
        ingested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (game_date, player_id, pitch_hand)
    )
    """,
    # Referee verdicts — the agentic reasoning gate. One row per lens per review.
    # packet_hash ties a clearance to exact content: re-rendering or re-captioning
    # changes the hash and invalidates the clearance, so an approval can never ride
    # along on content the panel never saw.
    """
    CREATE TABLE IF NOT EXISTS review_verdicts (
        verdict_id   VARCHAR PRIMARY KEY,
        target_kind  VARCHAR NOT NULL,
        target_id    VARCHAR NOT NULL,
        packet_hash  VARCHAR NOT NULL,
        lens         VARCHAR NOT NULL,
        verdict      VARCHAR NOT NULL,
        failure_mode VARCHAR,
        evidence     VARCHAR,
        confidence   DOUBLE,
        outcome      VARCHAR NOT NULL,
        reviewed_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # Studio job runs — sync, discovery, ingest. In-memory job state dies with
    # the server, which loses the answer to "what did last night's run find".
    # One row per run, steps_json holding the per-step outcome the UI replays.
    # Alpha-investing ledger — the season-long false-discovery budget. One row per
    # test charged, in charge order, so season wealth is a replay of this table
    # rather than a stored scalar that can drift from its own history. BH inside
    # scanner corrects a single run; this is the correction across the whole
    # exploration program, which is the family that actually produces posts.
    # battery_size records the comparisons the run made *behind* each charged
    # claim: the multiplicity the budget knowingly does not pay for.
    """
    CREATE TABLE IF NOT EXISTS discovery_ledger (
        charge_id    VARCHAR PRIMARY KEY,
        season       INTEGER NOT NULL,
        as_of        DATE NOT NULL,
        source       VARCHAR NOT NULL,
        claim_key    VARCHAR NOT NULL,
        family       VARCHAR,
        p_value      DOUBLE NOT NULL,
        alpha_j      DOUBLE NOT NULL,
        cost         DOUBLE NOT NULL,
        payout       DOUBLE NOT NULL,
        rejected     BOOLEAN NOT NULL,
        wealth_after DOUBLE NOT NULL,
        battery_size INTEGER,
        rule         VARCHAR,
        created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS studio_jobs (
        run_id      VARCHAR PRIMARY KEY,
        job         VARCHAR NOT NULL,
        season      INTEGER,
        started_at  TIMESTAMP NOT NULL,
        finished_at TIMESTAMP,
        ok          BOOLEAN,
        summary     VARCHAR,
        steps_json  JSON NOT NULL
    )
    """,
    # MLB's official Negro League record, 1920-1948 (sportId=1, leagueIds 426-432).
    # Kept out of player_season_stats so a modern-era query cannot sweep 1920s
    # rows into a "since 2010" claim. One row per player, season, team, group and
    # position: a player who changed clubs has one row per club, so season totals
    # sum rows. position is the fielding position on fielding rows and '-' on
    # hitting and pitching rows. player_name is NULL where MLB has no person
    # record (id 836242, 1932 and 1934 Baltimore Black Sox).
    """
    CREATE TABLE IF NOT EXISTS negro_league_season_stats (
        player_id     INTEGER NOT NULL,
        season        INTEGER NOT NULL,
        team_id       INTEGER NOT NULL,
        group_type    VARCHAR NOT NULL,
        position      VARCHAR NOT NULL,
        league_id     INTEGER NOT NULL,
        league_name   VARCHAR,
        player_name   VARCHAR,
        team_name     VARCHAR,
        stats_json    JSON NOT NULL,
        ingested_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (player_id, season, team_id, group_type, position)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS negro_league_teams (
        team_id       INTEGER NOT NULL,
        season        INTEGER NOT NULL,
        name          VARCHAR NOT NULL,
        abbreviation  VARCHAR,
        league_id     INTEGER NOT NULL,
        league_name   VARCHAR,
        ingested_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (team_id, season)
    )
    """,
    # Retrosheet's transaction database (tran.txt in tranDB.zip, layout in its
    # readme.txt), 1880-2009; MLB Stats API covers 2010 on. One row per line of
    # the file, keyed by line number because the file repeats a few identical
    # (transaction, player, type, teams) lines. Dates stay as Retrosheet writes
    # them, "yyyymmdd" with "00" for an unknown month or day. player is a
    # Retrosheet id, a name for a player Retrosheet has no id for, or NULL where
    # no player goes with the move (a player to be named, say).
    """
    CREATE TABLE IF NOT EXISTS retrosheet_transactions (
        line_no           INTEGER PRIMARY KEY,
        season            INTEGER NOT NULL,
        primary_date      VARCHAR NOT NULL,
        time              VARCHAR,
        primary_approx    VARCHAR,
        secondary_date    VARCHAR,
        secondary_approx  VARCHAR,
        transaction_id    INTEGER NOT NULL,
        player            VARCHAR,
        type              VARCHAR,
        from_team         VARCHAR,
        from_league       VARCHAR,
        to_team           VARCHAR,
        to_league         VARCHAR,
        draft_type        VARCHAR,
        draft_round       VARCHAR,
        pick_number       VARCHAR,
        info              VARCHAR,
        source            VARCHAR NOT NULL,
        ingested_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # The Chadwick Bureau person register (ODC-BY), loaded whole from its
    # people-*.csv files at one pinned commit. person_key is Chadwick's own
    # key_person, so a player with no MLBAM ID (most of the 19th century) still
    # has a key. mlbam_id is BIGINT to match Statcast's ID columns. No ID column
    # is UNIQUE: a duplicate must surface in xw_ambiguous, not abort the load.
    """
    CREATE TABLE IF NOT EXISTS people_register (
        person_key        VARCHAR PRIMARY KEY,
        mlbam_id          BIGINT,
        retro_id          VARCHAR,
        bbref_id          VARCHAR,
        fangraphs_id      VARCHAR,
        name_last         VARCHAR,
        name_first        VARCHAR,
        name_given        VARCHAR,
        birth_year        INTEGER,
        mlb_played_first  INTEGER,
        mlb_played_last   INTEGER,
        register_commit   VARCHAR NOT NULL,
        ingested_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # One row per current franchise: Lahman franchID to MLB API team_id and the
    # Statcast abbreviation. Statcast uses these 30 codes for every season from
    # 2015 on, so no eras; older relocations live in lahman_teams. C6 proves it.
    """
    CREATE TABLE IF NOT EXISTS team_franchise_seed (
        franch_id      VARCHAR PRIMARY KEY,
        mlb_team_id    INTEGER NOT NULL UNIQUE,
        statcast_abbr  VARCHAR NOT NULL UNIQUE
    )
    """,
    # The code owns these rows: rewrite them whole so an edit here always lands.
    "DELETE FROM team_franchise_seed",
    """
    INSERT INTO team_franchise_seed VALUES
        ('ANA', 108, 'LAA'),
        ('ARI', 109, 'AZ'),
        ('ATL', 144, 'ATL'),
        ('BAL', 110, 'BAL'),
        ('BOS', 111, 'BOS'),
        ('CHC', 112, 'CHC'),
        ('CHW', 145, 'CWS'),
        ('CIN', 113, 'CIN'),
        ('CLE', 114, 'CLE'),
        ('COL', 115, 'COL'),
        ('DET', 116, 'DET'),
        ('FLA', 146, 'MIA'),
        ('HOU', 117, 'HOU'),
        ('KCR', 118, 'KC'),
        ('LAD', 119, 'LAD'),
        ('MIL', 158, 'MIL'),
        ('MIN', 142, 'MIN'),
        ('NYM', 121, 'NYM'),
        ('NYY', 147, 'NYY'),
        ('OAK', 133, 'ATH'),
        ('PHI', 143, 'PHI'),
        ('PIT', 134, 'PIT'),
        ('SDP', 135, 'SD'),
        ('SEA', 136, 'SEA'),
        ('SFG', 137, 'SF'),
        ('STL', 138, 'STL'),
        ('TBD', 139, 'TB'),
        ('TEX', 140, 'TEX'),
        ('TOR', 141, 'TOR'),
        ('WSN', 120, 'WSH')
    """,
    """
    CREATE TABLE IF NOT EXISTS game_win_probability (
        game_pk        INTEGER NOT NULL,
        at_bat_index   INTEGER NOT NULL,
        game_date      DATE,
        game_type      VARCHAR,
        inning         INTEGER,
        half_inning    VARCHAR,
        event          VARCHAR,
        description    VARCHAR,
        away_score     INTEGER,
        home_score     INTEGER,
        away_wp        DOUBLE,
        home_wp        DOUBLE,
        home_wpa       DOUBLE,
        leverage_index DOUBLE,
        padres_side    VARCHAR NOT NULL,
        ingested_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (game_pk, at_bat_index)
    )
    """,
)


# Views over the history tables. They sit after the tables, so a fresh database builds
# in order; an existing database keeps its untyped tables until the loader rebuilds them.
HISTORY_VIEWS: tuple[str, ...] = (
    # One row per completed plate appearance: the last pitch of each (game, at-bat), kept
    # when it carries the ending event. An at-bat with no event is not here; the PA check
    # counts it as incomplete. See openspec/changes/lab-plate-appearances.
    """
    CREATE OR REPLACE VIEW league_plate_appearances AS
    SELECT game_pk, CAST(game_date AS DATE) AS game_date, season, game_type, at_bat_number,
           batter, pitcher, stand, p_throws, inning, inning_topbot, home_team, away_team,
           CASE WHEN inning_topbot = 'Top' THEN away_team ELSE home_team END AS batting_team,
           outs_when_up, events, description AS last_pitch_description,
           pitch_number AS last_pitch_number, woba_value, woba_denom,
           estimated_woba_using_speedangle, launch_speed, launch_angle,
           events <> 'truncated_pa' AS is_pa,
           events NOT IN ('walk', 'intent_walk', 'hit_by_pitch', 'sac_fly', 'sac_bunt',
                          'sac_fly_double_play', 'sac_bunt_double_play', 'catcher_interf',
                          'truncated_pa') AS is_ab
    FROM statcast_all_pitches
    QUALIFY row_number() OVER (
        PARTITION BY game_pk, at_bat_number ORDER BY pitch_number DESC
    ) = 1 AND events IS NOT NULL
    """,
    """
    CREATE OR REPLACE VIEW league_hitter_days AS
    SELECT batter, game_date, season, game_type,
           count(*) FILTER (WHERE is_pa) AS pa,
           count(*) FILTER (WHERE is_ab) AS ab,
           count(*) FILTER (WHERE events IN ('single', 'double', 'triple', 'home_run')) AS h,
           count(*) FILTER (WHERE events = 'double') AS doubles,
           count(*) FILTER (WHERE events = 'triple') AS triples,
           count(*) FILTER (WHERE events = 'home_run') AS hr,
           count(*) FILTER (WHERE events IN ('walk', 'intent_walk')) AS bb,
           count(*) FILTER (WHERE events = 'intent_walk') AS ibb,
           count(*) FILTER (WHERE events = 'hit_by_pitch') AS hbp,
           count(*) FILTER (WHERE events IN ('strikeout', 'strikeout_double_play')) AS so,
           count(*) FILTER (WHERE events IN ('sac_fly', 'sac_fly_double_play')) AS sf,
           count(*) FILTER (WHERE events IN ('sac_bunt', 'sac_bunt_double_play')) AS sh,
           sum(woba_value) AS woba_num, sum(woba_denom) AS woba_denom
    FROM league_plate_appearances
    GROUP BY batter, game_date, season, game_type
    """,
    """
    CREATE OR REPLACE VIEW statcast_bat_tracking AS
    SELECT * FROM statcast_all_pitches WHERE bat_speed IS NOT NULL
    """,
    # One row per distinct event game (GAME_ID). A regular-season match is a four-digit
    # source_file row with the same season, date, home team and game number; "as" is the
    # All-Star file and any other file is postseason. A game that matches none is unmatched.
    """
    CREATE OR REPLACE VIEW retrosheet_event_games AS
    WITH eg AS (
        SELECT DISTINCT season, GAME_ID, substr(GAME_ID, 1, 3) AS home,
               substr(GAME_ID, 4, 8) AS game_day, substr(GAME_ID, 12, 1) AS game_number
        FROM retrosheet_events
    ), gl AS (
        SELECT season, strftime(game_date, '%Y%m%d') AS game_day, h_team AS home,
               CAST(game_number AS VARCHAR) AS game_number,
               CASE WHEN regexp_full_match(source_file, '\\d{4}') THEN 'regular_season'
                    WHEN lower(source_file) = 'as' THEN 'all_star'
                    ELSE 'postseason' END AS game_class,
               min(h_league) AS league_tag
        FROM retrosheet_game_logs GROUP BY ALL
    )
    SELECT eg.season, eg.GAME_ID, eg.home, eg.game_day, eg.game_number,
           coalesce(min(gl.game_class), 'unmatched') AS game_class,
           min(gl.league_tag) AS league_tag
    FROM eg LEFT JOIN gl USING (season, game_day, home, game_number)
    GROUP BY ALL
    """,
    """
    CREATE OR REPLACE VIEW retrosheet_events_matched AS
    SELECT season, GAME_ID, home, game_day, game_number, league_tag
    FROM retrosheet_event_games WHERE game_class = 'regular_season'
    """,
    """
    CREATE OR REPLACE VIEW retrosheet_events_by_season AS
    WITH ev AS (
        SELECT season,
               count(*) FILTER (WHERE game_class = 'regular_season') AS games_with_events,
               count(*) FILTER (WHERE game_class = 'postseason') AS postseason_games_with_events,
               count(*) FILTER (WHERE game_class = 'all_star') AS allstar_games_with_events,
               count(*) FILTER (WHERE game_class = 'unmatched') AS unmatched_games_with_events
        FROM retrosheet_event_games GROUP BY 1
    ), n AS (
        SELECT season, count(*) AS events FROM retrosheet_events GROUP BY 1
    ), gl AS (
        SELECT season, count(*) AS games FROM retrosheet_game_logs
        WHERE regexp_full_match(source_file, '\\d{4}') GROUP BY 1
    )
    SELECT gl.season, gl.games, coalesce(ev.games_with_events, 0) AS games_with_events,
           coalesce(ev.postseason_games_with_events, 0) AS postseason_games_with_events,
           coalesce(ev.allstar_games_with_events, 0) AS allstar_games_with_events,
           coalesce(ev.unmatched_games_with_events, 0) AS unmatched_games_with_events,
           coalesce(ev.postseason_games_with_events, 0) + coalesce(ev.allstar_games_with_events, 0)
               + coalesce(ev.unmatched_games_with_events, 0) AS other_games_with_events,
           coalesce(n.events, 0) AS events,
           coalesce(ev.games_with_events, 0) = gl.games AS complete,
           coalesce(ev.games_with_events, 0)::DOUBLE / gl.games AS pbp_share
    FROM gl LEFT JOIN ev USING (season) LEFT JOIN n USING (season) ORDER BY 1
    """,
)

XW_ALLOWLIST = """
CREATE TABLE IF NOT EXISTS xw_allowlist (
    source VARCHAR NOT NULL,
    source_id VARCHAR NOT NULL,
    reason VARCHAR NOT NULL CHECK (length(trim(reason)) > 0),
    reviewed_at TIMESTAMP DEFAULT now(),
    PRIMARY KEY (source, source_id)
)
"""

# A Lahman record whose bbrefID or retroID names someone else's register person. The claim named
# here is ignored when person keys are assigned, so two people stop sharing one key.
XW_LAHMAN_REJECTIONS = """
CREATE TABLE IF NOT EXISTS xw_lahman_rejections (
    player_id VARCHAR PRIMARY KEY,
    claim VARCHAR NOT NULL CHECK (claim IN ('bbref', 'retro', 'both')),
    evidence VARCHAR NOT NULL CHECK (length(trim(evidence)) > 0),
    reviewer VARCHAR NOT NULL CHECK (length(trim(reviewer)) > 0),
    reviewed_at TIMESTAMP DEFAULT now()
)
"""

# Team-seasons where Retrosheet's game logs and Lahman's totals disagree by 1-2 games. Lahman's
# W-L leaves forfeits out (the 1901-07-23 forfeit at CLE explains 1901 CLE and WS1); the other 23
# have no forfeit behind them and stay "unexplained". Code-owned: rewritten whole on every init.
HISTORY_KNOWN_DISAGREEMENTS = """
CREATE TABLE IF NOT EXISTS history_known_disagreements (
    season INTEGER NOT NULL,
    team_retro VARCHAR NOT NULL,
    reason VARCHAR NOT NULL CHECK (reason IN ('forfeit', 'unexplained')),
    PRIMARY KEY (season, team_retro)
)
"""

HISTORY_KNOWN_DISAGREEMENTS_SEED = (
    "DELETE FROM history_known_disagreements",
    """
    INSERT INTO history_known_disagreements VALUES
        (1872, 'BL1', 'unexplained'),
        (1872, 'BR1', 'unexplained'),
        (1872, 'BR2', 'unexplained'),
        (1872, 'MID', 'unexplained'),
        (1872, 'NY2', 'unexplained'),
        (1872, 'WS4', 'unexplained'),
        (1890, 'BR4', 'unexplained'),
        (1890, 'SL4', 'unexplained'),
        (1898, 'BLN', 'unexplained'),
        (1898, 'CHN', 'unexplained'),
        (1898, 'NY1', 'unexplained'),
        (1898, 'PHI', 'unexplained'),
        (1899, 'BLN', 'unexplained'),
        (1899, 'BRO', 'unexplained'),
        (1899, 'CIN', 'unexplained'),
        (1899, 'LS3', 'unexplained'),
        (1899, 'NY1', 'unexplained'),
        (1899, 'PIT', 'unexplained'),
        (1899, 'SLN', 'unexplained'),
        (1900, 'BRO', 'unexplained'),
        (1900, 'SLN', 'unexplained'),
        (1901, 'CLE', 'forfeit'),
        (1901, 'WS1', 'forfeit'),
        (1909, 'CIN', 'unexplained'),
        (1909, 'PIT', 'unexplained')
    """,
)

# C13: the hand-reviewed crosswalk between Lahman's 1920-1948 Negro League club-seasons and
# MLB's. A row with a NULL lahman_team_id is a club MLB lists and Lahman lacks; a row with a
# NULL mlb_team_id is a Lahman club MLB doesn't list. Each carries the reviewer's reason.
NEGRO_LEAGUE_CLUB_XW = """
CREATE TABLE IF NOT EXISTS negro_league_club_xw (
    season INTEGER NOT NULL,
    mlb_team_id INTEGER,
    lahman_team_id VARCHAR,
    reason VARCHAR NOT NULL CHECK (length(trim(reason)) > 0),
    reviewed_at TIMESTAMP DEFAULT now(),
    CHECK (mlb_team_id IS NOT NULL OR lahman_team_id IS NOT NULL)
)
"""

# Migration 2: who each per-player Statcast view includes. The four ingests write it at fetch
# time, one row per player-season per target table; the same-population views join the league
# table to it, so the ingests stay the one place that decides who is in.
STATCAST_TRACKED_PLAYERS = """
CREATE TABLE IF NOT EXISTS statcast_tracked_players (
    player_id INTEGER NOT NULL,
    season INTEGER NOT NULL,
    target_table VARCHAR NOT NULL
        CHECK (target_table IN ('statcast_pitches', 'statcast_batter_pitches',
                                'statcast_batted_balls')),
    sources VARCHAR[] NOT NULL,
    display_name VARCHAR,
    PRIMARY KEY (player_id, season, target_table)
)
"""

# Once a per-player table is retired its name belongs to a view, and these statements, which
# name the table, can no longer run against it.
CUTOVER_TABLES: tuple[str, ...] = (
    "statcast_pitches",
    "statcast_batter_pitches",
    "statcast_batted_balls",
)

DDL_STATEMENTS = (
    DDL_STATEMENTS
    + tuple(t.ddl() for t in TABLES)
    + (
        XW_ALLOWLIST,
        XW_LAHMAN_REJECTIONS,
        HISTORY_KNOWN_DISAGREEMENTS,
        NEGRO_LEAGUE_CLUB_XW,
        STATCAST_TRACKED_PLAYERS,
    )
    + HISTORY_KNOWN_DISAGREEMENTS_SEED
    + HISTORY_VIEWS
)


# Columns added to tables that already exist in the wild. ``CREATE TABLE IF NOT
# EXISTS`` is a no-op against an existing table, so editing a DDL block above
# does nothing to a database that has already been initialized — the module
# docstring promised additive migrations and had no mechanism to perform one.
# The failure is silent until a writer references the new column and the binder
# rejects it, which is exactly how the game_schedule score columns broke.
#
# Every entry is idempotent, so this list is append-only and safe to re-run.
COLUMN_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("consent_terms", "evidence VARCHAR"),
    ("consent_terms", "valid_through DATE"),
    ("ingest_runs", "source_version VARCHAR"),
    ("ingest_runs", "coverage_start DATE"),
    ("ingest_runs", "coverage_through DATE"),
    ("ingest_runs", "counts_json JSON"),
    ("ingest_runs", "checks_json JSON"),
    ("ingest_runs", "content_sha256 VARCHAR"),
    ("game_schedule", "home_score INTEGER"),
    ("game_schedule", "away_score INTEGER"),
    ("statcast_batter_exitvelo_barrels", "hard_hit_percent DOUBLE"),
    ("stat_candidates", "reject_reason VARCHAR"),
    ("tweet_drafts", "reject_reason VARCHAR"),
    ("tweet_drafts", "first_reply VARCHAR"),
    ("board_cards", "facts_hash VARCHAR"),
    ("board_cards", "call_json VARCHAR"),
    ("board_cards", "review_json VARCHAR"),
    ("lab_questions", "effect_bar DOUBLE"),
)


def _cut_over(conn: duckdb.DuckDBPyConnection) -> tuple[str, ...]:
    """The per-player Statcast names that are views now, so their table DDL must not run."""
    rows = conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'main' AND table_type = 'VIEW' AND table_name IN "
        f"({', '.join(repr(t) for t in CUTOVER_TABLES)})"
    ).fetchall()
    return tuple(str(r[0]) for r in rows)


def initialize(conn: duckdb.DuckDBPyConnection) -> None:
    """Create all tables idempotently, apply column migrations, record version.

    Args:
        conn: An open write-mode DuckDB connection to padres.db.
    """
    retired = _cut_over(conn)
    for stmt in DDL_STATEMENTS:
        if any(re.search(rf"\b(?:TABLE IF NOT EXISTS|ON) {t}\b", stmt) for t in retired):
            continue
        conn.execute(stmt)

    for table, column in COLUMN_MIGRATIONS:
        if table in retired:
            continue
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column}")
        except duckdb.Error as exc:
            # A migration that cannot apply must be loud: the alternative is a
            # writer failing later against a column nobody noticed was absent.
            logger.warning("Column migration %s.%s failed: %s", table, column, exc)

    current = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    recorded = current[0] if current else None

    if recorded is None:
        conn.execute("INSERT INTO schema_version (version) VALUES (?)", [SCHEMA_VERSION])
        logger.info("Initialized schema version %d", SCHEMA_VERSION)
    elif recorded < SCHEMA_VERSION:
        conn.execute("INSERT INTO schema_version (version) VALUES (?)", [SCHEMA_VERSION])
        logger.info("Migrated schema from %d to %d", recorded, SCHEMA_VERSION)
    else:
        logger.debug("Schema is current at version %d", recorded)
