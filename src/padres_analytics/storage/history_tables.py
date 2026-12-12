"""Typed column lists for the history tables (docs/DATA_MODEL.md section 2).

Generated from the loaded iMac tables' DESCRIBE output on December 11, 2026, then
reviewed. A column list is one "name TYPE, ..." string so the 120-, 161- and
165-column tables do not run to hundreds of lines. ``primary_key`` goes in the DDL;
``checked_key`` is verified by the loader after the insert, for the tables where an
index over millions of rows costs more than it protects. Either way a duplicate key
fails the load. Lahman tables with no verified key (``awards_players`` has 565
duplicate rows under its natural key, ``college_playing`` has NULLs, ``allstar_full``
has NULL game numbers) declare none.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import duckdb


@dataclass(frozen=True)
class TableSpec:
    """One history table: its typed columns and its key."""

    name: str
    columns: str
    primary_key: tuple[str, ...] = ()
    checked_key: tuple[str, ...] = ()

    @property
    def column_types(self) -> dict[str, str]:
        """Column name to type, in table order."""
        out: dict[str, str] = {}
        for part in _split(self.columns):
            name, _, kind = part.rpartition(" ")
            out[name.strip('"')] = kind
        return out

    def ddl(self, *, replace: bool = False) -> str:
        """The CREATE statement; ``replace`` rebuilds a table that loaded untyped."""
        key = f", PRIMARY KEY ({', '.join(self.primary_key)})" if self.primary_key else ""
        head = "CREATE OR REPLACE TABLE" if replace else "CREATE TABLE IF NOT EXISTS"
        return f"{head} {self.name} ({self.columns}{key})"


def _split(columns: str) -> list[str]:
    return [c.strip() for c in columns.split(",") if c.strip()]


TABLES: tuple[TableSpec, ...] = (
    TableSpec(
        "retrosheet_game_logs",
        (
            "game_date DATE, season INTEGER, source_file VARCHAR, date VARCHAR, game_number "
            "VARCHAR, day_of_week VARCHAR, v_team VARCHAR, v_league VARCHAR, v_game_number "
            "INTEGER, h_team VARCHAR, h_league VARCHAR, h_game_number INTEGER, v_score INTEGER, "
            "h_score INTEGER, length_outs INTEGER, day_night VARCHAR, completion_info VARCHAR, "
            "forfeit_info VARCHAR, protest_info VARCHAR, park_id VARCHAR, attendance INTEGER, "
            "time_of_game_minutes INTEGER, v_line_score VARCHAR, h_line_score VARCHAR, v_at_bats "
            "INTEGER, v_hits INTEGER, v_doubles INTEGER, v_triples INTEGER, v_home_runs INTEGER, "
            "v_rbi INTEGER, v_sacrifice_hits INTEGER, v_sacrifice_flies INTEGER, v_hit_by_pitch "
            "INTEGER, v_walks INTEGER, v_intentional_walks INTEGER, v_strikeouts INTEGER, "
            "v_stolen_bases INTEGER, v_caught_stealing INTEGER, v_grounded_into_double_plays "
            "INTEGER, v_catcher_interference INTEGER, v_left_on_base INTEGER, v_pitchers_used "
            "INTEGER, v_individual_earned_runs INTEGER, v_team_earned_runs INTEGER, "
            "v_wild_pitches INTEGER, v_balks INTEGER, v_putouts INTEGER, v_assists INTEGER, "
            "v_errors INTEGER, v_passed_balls INTEGER, v_double_plays INTEGER, v_triple_plays "
            "INTEGER, h_at_bats INTEGER, h_hits INTEGER, h_doubles INTEGER, h_triples INTEGER, "
            "h_home_runs INTEGER, h_rbi INTEGER, h_sacrifice_hits INTEGER, h_sacrifice_flies "
            "INTEGER, h_hit_by_pitch INTEGER, h_walks INTEGER, h_intentional_walks INTEGER, "
            "h_strikeouts INTEGER, h_stolen_bases INTEGER, h_caught_stealing INTEGER, "
            "h_grounded_into_double_plays INTEGER, h_catcher_interference INTEGER, h_left_on_base "
            "INTEGER, h_pitchers_used INTEGER, h_individual_earned_runs INTEGER, "
            "h_team_earned_runs INTEGER, h_wild_pitches INTEGER, h_balks INTEGER, h_putouts "
            "INTEGER, h_assists INTEGER, h_errors INTEGER, h_passed_balls INTEGER, h_double_plays "
            "INTEGER, h_triple_plays INTEGER, hp_umpire_id VARCHAR, hp_umpire_name VARCHAR, "
            '"1b_umpire_id" VARCHAR, "1b_umpire_name" VARCHAR, "2b_umpire_id" VARCHAR, '
            '"2b_umpire_name" VARCHAR, "3b_umpire_id" VARCHAR, "3b_umpire_name" VARCHAR, '
            "lf_umpire_id VARCHAR, lf_umpire_name VARCHAR, rf_umpire_id VARCHAR, rf_umpire_name "
            "VARCHAR, v_manager_id VARCHAR, v_manager_name VARCHAR, h_manager_id VARCHAR, "
            "h_manager_name VARCHAR, winning_pitcher_id VARCHAR, winning_pitcher_name VARCHAR, "
            "losing_pitcher_id VARCHAR, losing_pitcher_name VARCHAR, saving_pitcher_id VARCHAR, "
            "saving_pitcher_name VARCHAR, game_winning_rbi_id VARCHAR, game_winning_rbi_name "
            "VARCHAR, v_starting_pitcher_id VARCHAR, v_starting_pitcher_name VARCHAR, "
            "h_starting_pitcher_id VARCHAR, h_starting_pitcher_name VARCHAR, v_bat1_id VARCHAR, "
            "v_bat1_name VARCHAR, v_bat1_pos VARCHAR, v_bat2_id VARCHAR, v_bat2_name VARCHAR, "
            "v_bat2_pos VARCHAR, v_bat3_id VARCHAR, v_bat3_name VARCHAR, v_bat3_pos VARCHAR, "
            "v_bat4_id VARCHAR, v_bat4_name VARCHAR, v_bat4_pos VARCHAR, v_bat5_id VARCHAR, "
            "v_bat5_name VARCHAR, v_bat5_pos VARCHAR, v_bat6_id VARCHAR, v_bat6_name VARCHAR, "
            "v_bat6_pos VARCHAR, v_bat7_id VARCHAR, v_bat7_name VARCHAR, v_bat7_pos VARCHAR, "
            "v_bat8_id VARCHAR, v_bat8_name VARCHAR, v_bat8_pos VARCHAR, v_bat9_id VARCHAR, "
            "v_bat9_name VARCHAR, v_bat9_pos VARCHAR, h_bat1_id VARCHAR, h_bat1_name VARCHAR, "
            "h_bat1_pos VARCHAR, h_bat2_id VARCHAR, h_bat2_name VARCHAR, h_bat2_pos VARCHAR, "
            "h_bat3_id VARCHAR, h_bat3_name VARCHAR, h_bat3_pos VARCHAR, h_bat4_id VARCHAR, "
            "h_bat4_name VARCHAR, h_bat4_pos VARCHAR, h_bat5_id VARCHAR, h_bat5_name VARCHAR, "
            "h_bat5_pos VARCHAR, h_bat6_id VARCHAR, h_bat6_name VARCHAR, h_bat6_pos VARCHAR, "
            "h_bat7_id VARCHAR, h_bat7_name VARCHAR, h_bat7_pos VARCHAR, h_bat8_id VARCHAR, "
            "h_bat8_name VARCHAR, h_bat8_pos VARCHAR, h_bat9_id VARCHAR, h_bat9_name VARCHAR, "
            "h_bat9_pos VARCHAR, additional_info VARCHAR, acquisition_info VARCHAR, source "
            "VARCHAR"
        ),
        checked_key=("game_date", "h_team", "game_number", "source_file"),
    ),
    TableSpec(
        "retrosheet_events",
        (
            "GAME_ID VARCHAR, AWAY_TEAM_ID VARCHAR, INN_CT BIGINT, BAT_HOME_ID BIGINT, OUTS_CT "
            "BIGINT, BALLS_CT BIGINT, STRIKES_CT BIGINT, PITCH_SEQ_TX VARCHAR, AWAY_SCORE_CT "
            "BIGINT, HOME_SCORE_CT BIGINT, BAT_ID VARCHAR, BAT_HAND_CD VARCHAR, RESP_BAT_ID "
            "VARCHAR, RESP_BAT_HAND_CD VARCHAR, PIT_ID VARCHAR, PIT_HAND_CD VARCHAR, RESP_PIT_ID "
            "VARCHAR, RESP_PIT_HAND_CD VARCHAR, POS2_FLD_ID VARCHAR, POS3_FLD_ID VARCHAR, "
            "POS4_FLD_ID VARCHAR, POS5_FLD_ID VARCHAR, POS6_FLD_ID VARCHAR, POS7_FLD_ID VARCHAR, "
            "POS8_FLD_ID VARCHAR, POS9_FLD_ID VARCHAR, BASE1_RUN_ID VARCHAR, BASE2_RUN_ID "
            "VARCHAR, BASE3_RUN_ID VARCHAR, EVENT_TX VARCHAR, LEADOFF_FL BOOLEAN, PH_FL BOOLEAN, "
            "BAT_FLD_CD BIGINT, BAT_LINEUP_ID BIGINT, EVENT_CD BIGINT, BAT_EVENT_FL BOOLEAN, "
            "AB_FL BOOLEAN, H_CD BIGINT, SH_FL BOOLEAN, SF_FL BOOLEAN, EVENT_OUTS_CT BIGINT, "
            "DP_FL BOOLEAN, TP_FL BOOLEAN, RBI_CT BIGINT, WP_FL BOOLEAN, PB_FL BOOLEAN, FLD_CD "
            "BIGINT, BATTEDBALL_CD VARCHAR, BUNT_FL BOOLEAN, FOUL_FL BOOLEAN, BATTEDBALL_LOC_TX "
            "VARCHAR, ERR_CT BIGINT, ERR1_FLD_CD BIGINT, ERR1_CD VARCHAR, ERR2_FLD_CD BIGINT, "
            "ERR2_CD VARCHAR, ERR3_FLD_CD BIGINT, ERR3_CD VARCHAR, BAT_DEST_ID BIGINT, "
            "RUN1_DEST_ID BIGINT, RUN2_DEST_ID BIGINT, RUN3_DEST_ID BIGINT, BAT_PLAY_TX DOUBLE, "
            "RUN1_PLAY_TX VARCHAR, RUN2_PLAY_TX VARCHAR, RUN3_PLAY_TX VARCHAR, RUN1_SB_FL "
            "BOOLEAN, RUN2_SB_FL BOOLEAN, RUN3_SB_FL BOOLEAN, RUN1_CS_FL BOOLEAN, RUN2_CS_FL "
            "BOOLEAN, RUN3_CS_FL BOOLEAN, RUN1_PK_FL BOOLEAN, RUN2_PK_FL BOOLEAN, RUN3_PK_FL "
            "BOOLEAN, RUN1_RESP_PIT_ID VARCHAR, RUN2_RESP_PIT_ID VARCHAR, RUN3_RESP_PIT_ID "
            "VARCHAR, GAME_NEW_FL BOOLEAN, GAME_END_FL BOOLEAN, PR_RUN1_FL BOOLEAN, PR_RUN2_FL "
            "BOOLEAN, PR_RUN3_FL BOOLEAN, REMOVED_FOR_PR_RUN1_ID VARCHAR, REMOVED_FOR_PR_RUN2_ID "
            "VARCHAR, REMOVED_FOR_PR_RUN3_ID VARCHAR, REMOVED_FOR_PH_BAT_ID VARCHAR, "
            "REMOVED_FOR_PH_BAT_FLD_CD BIGINT, PO1_FLD_CD BIGINT, PO2_FLD_CD BIGINT, PO3_FLD_CD "
            "BIGINT, ASS1_FLD_CD BIGINT, ASS2_FLD_CD BIGINT, ASS3_FLD_CD BIGINT, ASS4_FLD_CD "
            "BIGINT, ASS5_FLD_CD BIGINT, EVENT_ID BIGINT, HOME_TEAM_ID VARCHAR, BAT_TEAM_ID "
            "VARCHAR, FLD_TEAM_ID VARCHAR, BAT_LAST_ID BIGINT, INN_NEW_FL BOOLEAN, INN_END_FL "
            "BOOLEAN, START_BAT_SCORE_CT BIGINT, START_FLD_SCORE_CT BIGINT, INN_RUNS_CT BIGINT, "
            "GAME_PA_CT BIGINT, INN_PA_CT BIGINT, PA_NEW_FL BOOLEAN, PA_TRUNC_FL BOOLEAN, "
            "START_BASES_CD BIGINT, END_BASES_CD BIGINT, BAT_START_FL BOOLEAN, RESP_BAT_START_FL "
            "BOOLEAN, BAT_ON_DECK_ID VARCHAR, BAT_IN_HOLD_ID VARCHAR, PIT_START_FL BOOLEAN, "
            "RESP_PIT_START_FL BOOLEAN, RUN1_FLD_CD BIGINT, RUN1_LINEUP_CD BIGINT, "
            "RUN1_ORIGIN_EVENT_ID BIGINT, RUN2_FLD_CD BIGINT, RUN2_LINEUP_CD BIGINT, "
            "RUN2_ORIGIN_EVENT_ID BIGINT, RUN3_FLD_CD BIGINT, RUN3_LINEUP_CD BIGINT, "
            "RUN3_ORIGIN_EVENT_ID BIGINT, RUN1_RESP_CAT_ID VARCHAR, RUN2_RESP_CAT_ID VARCHAR, "
            "RUN3_RESP_CAT_ID VARCHAR, PA_BALL_CT BIGINT, PA_CALLED_BALL_CT BIGINT, "
            "PA_INTENT_BALL_CT BIGINT, PA_PITCHOUT_BALL_CT BIGINT, PA_HITBATTER_BALL_CT BIGINT, "
            "PA_OTHER_BALL_CT BIGINT, PA_STRIKE_CT BIGINT, PA_CALLED_STRIKE_CT BIGINT, "
            "PA_SWINGMISS_STRIKE_CT BIGINT, PA_FOUL_STRIKE_CT BIGINT, PA_INPLAY_STRIKE_CT BIGINT, "
            "PA_OTHER_STRIKE_CT BIGINT, EVENT_RUNS_CT BIGINT, FLD_ID VARCHAR, BASE2_FORCE_FL "
            "BOOLEAN, BASE3_FORCE_FL BOOLEAN, BASE4_FORCE_FL BOOLEAN, BAT_SAFE_ERR_FL BOOLEAN, "
            "BAT_FATE_ID BIGINT, RUN1_FATE_ID BIGINT, RUN2_FATE_ID BIGINT, RUN3_FATE_ID BIGINT, "
            "FATE_RUNS_CT BIGINT, ASS6_FLD_CD BIGINT, ASS7_FLD_CD BIGINT, ASS8_FLD_CD BIGINT, "
            "ASS9_FLD_CD BIGINT, ASS10_FLD_CD BIGINT, UNKNOWN_OUT_EXC_FL BOOLEAN, "
            "UNCERTAIN_PLAY_EXC_FL BOOLEAN, season INTEGER"
        ),
        checked_key=("GAME_ID", "EVENT_ID"),
    ),
    TableSpec(
        "statcast_all_pitches",
        (
            "pitch_type VARCHAR, game_date VARCHAR, release_speed DOUBLE, release_pos_x DOUBLE, "
            "release_pos_z DOUBLE, player_name VARCHAR, batter BIGINT, pitcher BIGINT, events "
            "VARCHAR, description VARCHAR, spin_dir BIGINT, spin_rate_deprecated BIGINT, "
            "break_angle_deprecated BIGINT, break_length_deprecated BIGINT, zone BIGINT, des "
            "VARCHAR, game_type VARCHAR, stand VARCHAR, p_throws VARCHAR, home_team VARCHAR, "
            "away_team VARCHAR, type VARCHAR, hit_location BIGINT, bb_type VARCHAR, balls BIGINT, "
            "strikes BIGINT, game_year BIGINT, pfx_x DOUBLE, pfx_z DOUBLE, plate_x DOUBLE, "
            "plate_z DOUBLE, on_3b BIGINT, on_2b BIGINT, on_1b BIGINT, outs_when_up BIGINT, "
            "inning BIGINT, inning_topbot VARCHAR, hc_x DOUBLE, hc_y DOUBLE, tfs_deprecated "
            "BIGINT, tfs_zulu_deprecated BIGINT, umpire BIGINT, sv_id VARCHAR, vx0 DOUBLE, vy0 "
            "DOUBLE, vz0 DOUBLE, ax DOUBLE, ay DOUBLE, az DOUBLE, sz_top DOUBLE, sz_bot DOUBLE, "
            "hit_distance_sc BIGINT, launch_speed DOUBLE, launch_angle BIGINT, effective_speed "
            "DOUBLE, release_spin_rate BIGINT, release_extension DOUBLE, game_pk BIGINT, "
            "fielder_2 BIGINT, fielder_3 BIGINT, fielder_4 BIGINT, fielder_5 BIGINT, fielder_6 "
            "BIGINT, fielder_7 BIGINT, fielder_8 BIGINT, fielder_9 BIGINT, release_pos_y DOUBLE, "
            "estimated_ba_using_speedangle DOUBLE, estimated_woba_using_speedangle DOUBLE, "
            "woba_value DOUBLE, woba_denom BIGINT, babip_value BIGINT, iso_value BIGINT, "
            "launch_speed_angle BIGINT, at_bat_number BIGINT, pitch_number BIGINT, pitch_name "
            "VARCHAR, home_score BIGINT, away_score BIGINT, bat_score BIGINT, fld_score BIGINT, "
            "post_away_score BIGINT, post_home_score BIGINT, post_bat_score BIGINT, "
            "post_fld_score BIGINT, if_fielding_alignment VARCHAR, of_fielding_alignment VARCHAR, "
            "spin_axis BIGINT, delta_home_win_exp DOUBLE, delta_run_exp DOUBLE, bat_speed DOUBLE, "
            "swing_length DOUBLE, miss_distance DOUBLE, estimated_slg_using_speedangle DOUBLE, "
            "delta_pitcher_run_exp DOUBLE, hyper_speed DOUBLE, home_score_diff BIGINT, "
            "bat_score_diff BIGINT, home_win_exp DOUBLE, bat_win_exp DOUBLE, age_pit_legacy "
            "BIGINT, age_bat_legacy BIGINT, age_pit BIGINT, age_bat BIGINT, n_thruorder_pitcher "
            "BIGINT, n_priorpa_thisgame_player_at_bat BIGINT, pitcher_days_since_prev_game "
            "BIGINT, batter_days_since_prev_game BIGINT, pitcher_days_until_next_game BIGINT, "
            "batter_days_until_next_game BIGINT, api_break_z_with_gravity DOUBLE, api_break_x_arm "
            "DOUBLE, api_break_x_batter_in DOUBLE, arm_angle DOUBLE, attack_angle DOUBLE, "
            "attack_direction DOUBLE, swing_path_tilt DOUBLE, "
            "intercept_ball_minus_batter_pos_x_inches DOUBLE, "
            "intercept_ball_minus_batter_pos_y_inches DOUBLE, season BIGINT"
        ),
        checked_key=("game_pk", "at_bat_number", "pitch_number"),
    ),
    TableSpec(
        "lahman_allstar_full",
        (
            "playerID VARCHAR, yearID BIGINT, gameNum BIGINT, gameID VARCHAR, teamID VARCHAR, "
            "lgID VARCHAR, GP BIGINT, startingPos VARCHAR"
        ),
    ),
    TableSpec(
        "lahman_appearances",
        (
            "yearID BIGINT, teamID VARCHAR, lgID VARCHAR, playerID VARCHAR, G_all BIGINT, GS "
            "BIGINT, G_batting BIGINT, G_defense BIGINT, G_p BIGINT, G_c BIGINT, G_1b BIGINT, "
            "G_2b BIGINT, G_3b BIGINT, G_ss BIGINT, G_lf BIGINT, G_cf BIGINT, G_rf BIGINT, G_of "
            "BIGINT, G_dh BIGINT, G_ph BIGINT, G_pr BIGINT"
        ),
        primary_key=("yearID", "teamID", "playerID"),
    ),
    TableSpec(
        "lahman_awards_managers",
        (
            "playerID VARCHAR, awardID VARCHAR, yearID BIGINT, lgID VARCHAR, tie VARCHAR, notes "
            "VARCHAR"
        ),
        primary_key=("playerID", "awardID", "yearID", "lgID"),
    ),
    TableSpec(
        "lahman_awards_players",
        (
            "playerID VARCHAR, awardID VARCHAR, yearID BIGINT, lgID VARCHAR, tie VARCHAR, notes "
            "VARCHAR"
        ),
    ),
    TableSpec(
        "lahman_awards_share_managers",
        (
            "awardID VARCHAR, yearID BIGINT, lgID VARCHAR, playerID VARCHAR, pointsWon BIGINT, "
            "pointsMax BIGINT, votesFirst BIGINT"
        ),
        primary_key=("awardID", "yearID", "lgID", "playerID"),
    ),
    TableSpec(
        "lahman_awards_share_players",
        (
            "awardID VARCHAR, yearID BIGINT, lgID VARCHAR, playerID VARCHAR, pointsWon BIGINT, "
            "pointsMax BIGINT, votesFirst BIGINT"
        ),
        primary_key=("awardID", "yearID", "lgID", "playerID"),
    ),
    TableSpec(
        "lahman_batting",
        (
            "playerID VARCHAR, yearID BIGINT, stint BIGINT, teamID VARCHAR, lgID VARCHAR, G "
            'BIGINT, AB BIGINT, R BIGINT, H BIGINT, "2B" BIGINT, "3B" BIGINT, HR BIGINT, RBI '
            "BIGINT, SB BIGINT, CS BIGINT, BB BIGINT, SO BIGINT, IBB BIGINT, HBP BIGINT, SH "
            "BIGINT, SF BIGINT, GIDP BIGINT"
        ),
        primary_key=("playerID", "yearID", "stint"),
    ),
    TableSpec(
        "lahman_batting_post",
        (
            "yearID BIGINT, round VARCHAR, playerID VARCHAR, teamID VARCHAR, lgID VARCHAR, G "
            'BIGINT, AB BIGINT, R BIGINT, H BIGINT, "2B" BIGINT, "3B" BIGINT, HR BIGINT, RBI '
            "BIGINT, SB BIGINT, CS BIGINT, BB BIGINT, SO BIGINT, IBB BIGINT, HBP BIGINT, SH "
            "BIGINT, SF BIGINT, GIDP BIGINT"
        ),
        primary_key=("yearID", "round", "playerID"),
    ),
    TableSpec(
        "lahman_college_playing",
        ("playerID VARCHAR, schoolID VARCHAR, yearID BIGINT"),
    ),
    TableSpec(
        "lahman_fielding",
        (
            "playerID VARCHAR, yearID BIGINT, stint BIGINT, teamID VARCHAR, lgID VARCHAR, POS "
            "VARCHAR, G BIGINT, GS BIGINT, InnOuts BIGINT, PO BIGINT, A BIGINT, E BIGINT, DP "
            "BIGINT, PB BIGINT, WP BIGINT, SB BIGINT, CS BIGINT, ZR BIGINT"
        ),
        primary_key=("playerID", "yearID", "stint", "POS"),
    ),
    TableSpec(
        "lahman_fielding_of",
        ("playerID VARCHAR, yearID BIGINT, stint BIGINT, Glf BIGINT, Gcf BIGINT, Grf BIGINT"),
        primary_key=("playerID", "yearID", "stint"),
    ),
    TableSpec(
        "lahman_fielding_ofsplit",
        (
            "playerID VARCHAR, yearID BIGINT, stint BIGINT, teamID VARCHAR, lgID VARCHAR, POS "
            "VARCHAR, G BIGINT, GS BIGINT, InnOuts BIGINT, PO BIGINT, A BIGINT, E BIGINT, DP "
            "BIGINT, PB BIGINT, WP VARCHAR, SB BIGINT, CS BIGINT, ZR VARCHAR"
        ),
        primary_key=("playerID", "yearID", "stint", "POS"),
    ),
    TableSpec(
        "lahman_fielding_post",
        (
            "playerID VARCHAR, yearID BIGINT, teamID VARCHAR, lgID VARCHAR, round VARCHAR, POS "
            "VARCHAR, G BIGINT, GS BIGINT, InnOuts BIGINT, PO BIGINT, A BIGINT, E BIGINT, DP "
            "BIGINT, TP BIGINT, PB BIGINT, SB BIGINT, CS BIGINT"
        ),
        primary_key=("playerID", "yearID", "round", "POS"),
    ),
    TableSpec(
        "lahman_hall_of_fame",
        (
            "playerID VARCHAR, yearid BIGINT, votedBy VARCHAR, ballots BIGINT, needed BIGINT, "
            "votes BIGINT, inducted VARCHAR, category VARCHAR, needed_note VARCHAR"
        ),
        primary_key=("playerID", "yearid", "votedBy"),
    ),
    TableSpec(
        "lahman_home_games",
        (
            "yearkey BIGINT, leaguekey VARCHAR, teamkey VARCHAR, parkkey VARCHAR, spanfirst DATE, "
            "spanlast DATE, games BIGINT, openings BIGINT, attendance BIGINT"
        ),
        primary_key=("yearkey", "leaguekey", "teamkey", "parkkey", "spanfirst"),
    ),
    TableSpec(
        "lahman_managers",
        (
            "playerID VARCHAR, yearID BIGINT, teamID VARCHAR, lgID VARCHAR, inseason BIGINT, G "
            "BIGINT, W BIGINT, L BIGINT, rank BIGINT, plyrMgr VARCHAR"
        ),
        primary_key=("yearID", "teamID", "inseason"),
    ),
    TableSpec(
        "lahman_managers_half",
        (
            "playerID VARCHAR, yearID BIGINT, teamID VARCHAR, lgID VARCHAR, inseason BIGINT, half "
            "BIGINT, G BIGINT, W BIGINT, L BIGINT, rank BIGINT"
        ),
        primary_key=("playerID", "yearID", "teamID", "half"),
    ),
    TableSpec(
        "lahman_parks",
        (
            "ID BIGINT, parkalias VARCHAR, parkkey VARCHAR, parkname VARCHAR, city VARCHAR, state "
            "VARCHAR, country VARCHAR"
        ),
        primary_key=("parkkey",),
    ),
    TableSpec(
        "lahman_people",
        (
            "ID BIGINT, playerID VARCHAR, birthYear BIGINT, birthMonth BIGINT, birthDay BIGINT, "
            "birthCity VARCHAR, birthCountry VARCHAR, birthState VARCHAR, deathYear BIGINT, "
            "deathMonth BIGINT, deathDay BIGINT, deathCountry VARCHAR, deathState VARCHAR, "
            "deathCity VARCHAR, nameFirst VARCHAR, nameLast VARCHAR, nameGiven VARCHAR, weight "
            "BIGINT, height BIGINT, bats VARCHAR, throws VARCHAR, debut DATE, bbrefID VARCHAR, "
            "finalGame DATE, retroID VARCHAR"
        ),
        primary_key=("playerID",),
    ),
    TableSpec(
        "lahman_pitching",
        (
            "playerID VARCHAR, yearID BIGINT, stint BIGINT, teamID VARCHAR, lgID VARCHAR, W "
            "BIGINT, L BIGINT, G BIGINT, GS BIGINT, CG BIGINT, SHO BIGINT, SV BIGINT, IPouts "
            "BIGINT, H BIGINT, ER BIGINT, HR BIGINT, BB BIGINT, SO BIGINT, BAOpp DOUBLE, ERA "
            "DOUBLE, IBB BIGINT, WP BIGINT, HBP BIGINT, BK BIGINT, BFP BIGINT, GF BIGINT, R "
            "BIGINT, SH BIGINT, SF BIGINT, GIDP BIGINT"
        ),
        primary_key=("playerID", "yearID", "stint"),
    ),
    TableSpec(
        "lahman_pitching_post",
        (
            "playerID VARCHAR, yearID BIGINT, round VARCHAR, teamID VARCHAR, lgID VARCHAR, W "
            "BIGINT, L BIGINT, G BIGINT, GS BIGINT, CG BIGINT, SHO BIGINT, SV BIGINT, IPouts "
            "BIGINT, H BIGINT, ER BIGINT, HR BIGINT, BB BIGINT, SO BIGINT, BAOpp DOUBLE, ERA "
            "DOUBLE, IBB BIGINT, WP BIGINT, HBP BIGINT, BK BIGINT, BFP BIGINT, GF BIGINT, R "
            "BIGINT, SH BIGINT, SF BIGINT, GIDP BIGINT"
        ),
        primary_key=("playerID", "yearID", "round"),
    ),
    TableSpec(
        "lahman_salaries",
        ("yearID BIGINT, teamID VARCHAR, lgID VARCHAR, playerID VARCHAR, salary BIGINT"),
        primary_key=("yearID", "teamID", "playerID"),
    ),
    TableSpec(
        "lahman_schools",
        ("schoolID VARCHAR, name_full VARCHAR, city VARCHAR, state VARCHAR, country VARCHAR"),
        primary_key=("schoolID",),
    ),
    TableSpec(
        "lahman_series_post",
        (
            "yearID BIGINT, round VARCHAR, teamIDwinner VARCHAR, lgIDwinner VARCHAR, teamIDloser "
            "VARCHAR, lgIDloser VARCHAR, wins BIGINT, losses BIGINT, ties BIGINT"
        ),
        primary_key=("yearID", "round"),
    ),
    TableSpec(
        "lahman_teams",
        (
            "yearID BIGINT, lgID VARCHAR, teamID VARCHAR, franchID VARCHAR, divID VARCHAR, Rank "
            "BIGINT, G BIGINT, Ghome BIGINT, W BIGINT, L BIGINT, DivWin VARCHAR, WCWin VARCHAR, "
            'LgWin VARCHAR, WSWin VARCHAR, R BIGINT, AB BIGINT, H BIGINT, "2B" BIGINT, "3B" '
            "BIGINT, HR BIGINT, BB BIGINT, SO BIGINT, SB BIGINT, CS BIGINT, HBP BIGINT, SF "
            "BIGINT, RA BIGINT, ER BIGINT, ERA DOUBLE, CG BIGINT, SHO BIGINT, SV BIGINT, IPouts "
            "BIGINT, HA BIGINT, HRA BIGINT, BBA BIGINT, SOA BIGINT, E BIGINT, DP BIGINT, FP "
            "DOUBLE, name VARCHAR, park VARCHAR, attendance BIGINT, BPF BIGINT, PPF BIGINT, "
            "teamIDBR VARCHAR, teamIDlahman45 VARCHAR, teamIDretro VARCHAR"
        ),
        primary_key=("yearID", "teamID"),
    ),
    TableSpec(
        "lahman_teams_franchises",
        ("franchID VARCHAR, franchName VARCHAR, active VARCHAR, NAassoc VARCHAR"),
        primary_key=("franchID",),
    ),
    TableSpec(
        "lahman_teams_half",
        (
            "yearID BIGINT, lgID VARCHAR, teamID VARCHAR, Half BIGINT, divID VARCHAR, DivWin "
            "VARCHAR, Rank BIGINT, G BIGINT, W BIGINT, L BIGINT"
        ),
        primary_key=("yearID", "teamID", "Half"),
    ),
)
BY_NAME: dict[str, TableSpec] = {t.name: t for t in TABLES}


# Columns a source file may lack, each with the last season it is allowed to be missing
# and why: (table, column, last_season_missing, reason). Anything else missing fails.
SCHEMA_ALLOWED_GAPS: tuple[tuple[str, str, int, str], ...] = ()


def schema_drift(
    spec: TableSpec,
    actual: dict[str, str],
    *,
    season: int | None = None,
    ignore: frozenset[str] = frozenset(),
    null_columns: frozenset[str] = frozenset(),
) -> list[str]:
    """Problems between one source's columns and the DDL; empty means no drift.

    Args:
        spec: The table the source loads into.
        actual: The source's column names and DuckDB types, as ``DESCRIBE`` reports them.
        season: The source file's season, for ``SCHEMA_ALLOWED_GAPS``; ``None`` allows none.
        ignore: Columns the loader adds itself (``season``, ``source``), skipped on both sides.
        null_columns: Columns that hold no value in this source. A column with no values
            has no real type (parquet writes an all-NULL float column as BIGINT), so its
            type may differ; a column with values may not.

    Returns:
        One message per missing, extra or differently typed column.
    """
    want = {c: t for c, t in spec.column_types.items() if c not in ignore}
    have = {c: t for c, t in actual.items() if c not in ignore}
    allowed = {
        c
        for t, c, last, _ in SCHEMA_ALLOWED_GAPS
        if t == spec.name and season is not None and season <= last
    }
    problems = [f"missing {c}" for c in want if c not in have and c not in allowed]
    problems += [f"extra {c}" for c in have if c not in want]
    problems += [
        f"{c} is {have[c]}, DDL says {want[c]}"
        for c in want
        if c in have and have[c] != want[c] and c not in null_columns
    ]
    return problems


def header_drift(spec: TableSpec, header: tuple[str, ...], *, ignore: frozenset[str]) -> list[str]:
    """Problems between a CSV header row and the DDL's column order, ignoring loader columns."""
    want = tuple(c for c in spec.column_types if c not in ignore)
    return [] if header == want else [f"header differs from DDL: {header} vs {want}"]


def duplicate_keys(
    conn: duckdb.DuckDBPyConnection, spec: TableSpec, *, limit: int = 20
) -> list[tuple[object, ...]]:
    """Rows of ``spec.checked_key`` values that appear more than once; empty means unique."""
    key = ", ".join(spec.checked_key)
    return conn.execute(
        f"SELECT {key}, count(*) FROM {spec.name} GROUP BY {key} HAVING count(*) > 1 "
        f"ORDER BY 1 LIMIT {limit}"
    ).fetchall()


# Games the loader leaves out because their copies disagree, each with the reason. A game
# whose copies are identical needs no entry: ``drop_exact_duplicates`` keeps one and counts.
EVENTS_EXCLUDED_GAMES: dict[str, str] = {
    "PRG193512012": (
        "Retrosheet's 1935 .EVR lists the game twice with different scoring (37 events, "
        "most columns differ). Excluded until someone decides which copy is right."
    ),
}


def drop_exact_duplicates(conn: duckdb.DuckDBPyConnection, spec: TableSpec) -> int:
    """Delete rows that repeat another row on every column, keeping one copy of each.

    Only rows whose ``checked_key`` repeats are touched. A key whose copies differ stays
    duplicated, so ``duplicate_keys`` still reports it.

    Returns:
        How many rows were deleted.
    """
    cols = ", ".join(f'"{c}"' for c in spec.column_types)
    key = ", ".join(spec.checked_key)
    before = conn.execute(f"SELECT count(*) FROM {spec.name}").fetchall()[0][0]
    conn.execute(
        f"CREATE OR REPLACE TEMP TABLE _kept AS SELECT DISTINCT {cols} FROM {spec.name} "
        f"WHERE ({key}) IN (SELECT {key} FROM {spec.name} GROUP BY {key} HAVING count(*) > 1)"
    )
    conn.execute(f"DELETE FROM {spec.name} WHERE ({key}) IN (SELECT {key} FROM _kept)")
    conn.execute(f"INSERT INTO {spec.name} BY NAME SELECT * FROM _kept")
    conn.execute("DROP TABLE _kept")
    after = conn.execute(f"SELECT count(*) FROM {spec.name}").fetchall()[0][0]
    return before - after
