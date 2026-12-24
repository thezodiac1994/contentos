"""Home hold cards expose the latest failed critique scores next to each bar's minimum."""

from contentos.ops import PostgresOpsBackend, PostgresOpsStore
from tests.pipeline.seed import seed_video


def _insert_run(
    conn,
    video_id,
    kind,
    score,
    threshold,
    passed,
    *,
    retry_round=0,
    loop_no=0,
    max_cosine=None,
    notes=None,
):
    conn.execute(
        """
        INSERT INTO critique_runs
          (video_id, kind, retry_round, loop_no, scores, total_score, threshold, max_cosine, passed, notes)
        VALUES (%s, %s, %s, %s, '{}'::jsonb, %s, %s, %s, %s, %s::jsonb)
        """,
        (video_id, kind, retry_round, loop_no, score, threshold, max_cosine, passed, notes or "[]"),
    )


def test_home_hold_cards_show_failed_bar_scores_and_minimums(db_url, conn):
    video_id = seed_video(conn, key="synthetic:failed-bars")
    _insert_run(conn, video_id, "script", 70, 78, False, loop_no=0)
    _insert_run(conn, video_id, "hook_alignment", 81, 80, True, loop_no=0)
    _insert_run(
        conn,
        video_id,
        "script",
        76,
        78,
        False,
        loop_no=2,
        notes='["hook opens with a passive clause", "citations missing on scene 4"]',
    )
    _insert_run(
        conn,
        video_id,
        "hook_alignment",
        78,
        80,
        False,
        loop_no=2,
        notes='["the promise is first addressed at 22s; it must be by 15s"]',
    )
    _insert_run(conn, video_id, "originality", 82, 25, True, loop_no=2, max_cosine=0.18)
    _insert_run(conn, video_id, "grip", 40, 70, False, loop_no=2, notes='["leaves at 42s: pacing stalls on definitions"]')
    conn.execute(
        "UPDATE videos SET hold = 'quality_floor', hold_reason = %s WHERE id = %s",
        ("three drafts failed: script, hook_alignment", video_id),
    )

    home = PostgresOpsBackend(db_url).get_home_data(PostgresOpsStore(db_url))
    expected = [
        {"kind": "script", "label": "script", "score": 76.0, "threshold": 78.0},
        {"kind": "hook_alignment", "label": "hook alignment", "score": 78.0, "threshold": 80.0},
        {"kind": "grip", "label": "grip", "score": 40.0, "threshold": 70.0},
    ]

    card = next(b for b in home["breakers"] if b["video_id"] == str(video_id))
    video = next(v for v in home["todays_videos"] if v["video_id"] == str(video_id))
    assert card["breaker"] == "quality_floor"
    assert card["failed_bars"] == expected
    assert video["hold"] == "quality_floor"
    assert video["failed_bars"] == expected
    feedback_expected = [
        {
            "kind": "script",
            "label": "script",
            "score": 76.0,
            "threshold": 78.0,
            "lines": ["hook opens with a passive clause", "citations missing on scene 4"],
        },
        {
            "kind": "hook_alignment",
            "label": "hook alignment",
            "score": 78.0,
            "threshold": 80.0,
            "lines": ["the promise is first addressed at 22s; it must be by 15s"],
        },
        {
            "kind": "grip",
            "label": "grip",
            "score": 40.0,
            "threshold": 70.0,
            "lines": ["leaves at 42s: pacing stalls on definitions"],
        },
    ]
    assert card["critique_feedback"] == feedback_expected
    assert video["critique_feedback"] == feedback_expected


def test_home_hold_cards_keep_failed_bars_on_non_quality_holds(db_url, conn):
    video_id = seed_video(conn, key="synthetic:claim-failed-bars")
    _insert_run(conn, video_id, "packaging", 71, 75, False, loop_no=1)
    conn.execute(
        "UPDATE videos SET hold = 'brand_safety_or_claim', hold_reason = %s WHERE id = %s",
        ("claim notice during soak", video_id),
    )

    home = PostgresOpsBackend(db_url).get_home_data(PostgresOpsStore(db_url))
    expected = [{"kind": "packaging", "label": "packaging", "score": 71.0, "threshold": 75.0}]
    card = next(b for b in home["breakers"] if b["video_id"] == str(video_id))
    video = next(v for v in home["todays_videos"] if v["video_id"] == str(video_id))
    assert card["breaker"] == "brand_safety_or_claim"
    assert card["failed_bars"] == expected
    assert video["failed_bars"] == expected
