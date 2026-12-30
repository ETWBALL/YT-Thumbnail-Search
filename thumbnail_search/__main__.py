from __future__ import annotations

import argparse
import json
import logging
import os
import sys

from thumbnail_search.config import (
    ADD_THUMBNAILS_LIMIT,
    API_HOST,
    API_PORT,
    CAPTION_PREVIOUS_LIMIT,
    DEFAULT_TARGET,
    MIN_VIDEOS_PER_CHANNEL,
)


def _configure_cli_logging() -> None:
    """Show caption attempt lines on stderr for local runs and GitHub Actions."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    logging.getLogger("thumbnail_search").setLevel(logging.INFO)


def _parse_shard(value: str | None) -> tuple[int, int] | None:
    if not value:
        return None
    index, _, total = value.partition("/")
    shard = (int(index), int(total))
    if shard[1] < 1 or not 0 <= shard[0] < shard[1]:
        raise ValueError("--shard must look like 0/4 with 0 <= i < n")
    return shard


def _write_job_summary(title: str, summary: dict) -> None:
    """Mirror a run summary to the GitHub Actions job summary, if present.

    The run page shows this without sign-in, unlike the job log.
    """
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    lines = [f"## {title}", ""]
    headline = summary.get("result_summary")
    if headline:
        lines += [str(headline), ""]
    for key, value in summary.items():
        if key == "result_summary" or isinstance(value, (dict, list)):
            continue
        lines.append(f"- **{key}**: {value}")
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    _configure_cli_logging()
    parser = argparse.ArgumentParser(description="YouTube thumbnail search backend")
    sub = parser.add_subparsers(dest="command", required=True)

    index_parser = sub.add_parser("index", help="Sample whole channels and build the LanceDB index")
    index_parser.add_argument("--target", type=int, default=DEFAULT_TARGET)
    index_parser.add_argument("--min-videos", type=int, default=MIN_VIDEOS_PER_CHANNEL)
    index_parser.add_argument("--overwrite", action="store_true")

    serve_parser = sub.add_parser("serve", help="Run the search API")
    serve_parser.add_argument("--host", default=API_HOST)
    serve_parser.add_argument("--port", type=int, default=API_PORT)

    search_parser = sub.add_parser("search", help="Run a text query from the CLI")
    search_parser.add_argument("query")
    search_parser.add_argument("--limit", type=int, default=8)
    search_parser.add_argument("--sort", default=None, help="match, blend, or outlier")

    similar_parser = sub.add_parser("similar", help="Find similar thumbnails for a video id")
    similar_parser.add_argument("video_id")
    similar_parser.add_argument("--limit", type=int, default=8)

    caption_parser = sub.add_parser("caption", help="Caption and tag indexed thumbnails with Gemma 4")
    caption_parser.add_argument("--force", action="store_true", help="Ignore the caption cache and retag")
    caption_parser.add_argument("--limit", type=int, default=None, help="Caption at most this many unfinished thumbnails")

    tag_parser = sub.add_parser("tag", help="Re-run curiosity and scroll-stopper tagging on indexed thumbnails")
    tag_parser.add_argument("--force", action="store_true", help="Ignore the caption cache and retag")
    tag_parser.add_argument("--limit", type=int, default=None, help="Tag at most this many unfinished thumbnails")

    sub.add_parser("redo-captions", help="Redo stored captions that are model reasoning text")
    sub.add_parser("resolve-favorites", help="Resolve favorites.txt entries to YouTube channel IDs")

    rss_parser = sub.add_parser("update-rss", help="Index new uploads from tracked channel RSS feeds")
    rss_parser.add_argument("--loop", action="store_true")
    rss_parser.add_argument("--interval-hours", type=float, default=6.0)
    rss_parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Index and caption at most this many thumbnails this run",
    )

    add_parser = sub.add_parser(
        "add-thumbnails",
        help="Find and index new uploads without captioning them",
    )
    add_parser.add_argument(
        "--limit",
        type=int,
        default=ADD_THUMBNAILS_LIMIT,
        help="Index at most this many new thumbnails this run",
    )

    backfill_parser = sub.add_parser(
        "backfill-thumbnails",
        help="Index older catalog uploads beyond the RSS window (yt-dlp, uncaptioned)",
    )
    backfill_parser.add_argument("--limit", type=int, default=ADD_THUMBNAILS_LIMIT,
                                 help="Index at most this many thumbnails this run")
    backfill_parser.add_argument("--per-channel", type=int, default=50,
                                 help="Most recent uploads to inspect per registry channel")

    discover_parser = sub.add_parser(
        "discover-channels",
        help="Search YouTube for new channels and append them to channels.csv as tier3",
    )
    discover_parser.add_argument("--count", type=int, default=500,
                                 help="Add at most this many new channels")
    discover_parser.add_argument("--min-subscribers", type=int, default=None,
                                 help="Reject channels with a known subscriber count below this")

    caption_previous_parser = sub.add_parser(
        "caption-previous",
        help=(
            "Scan every indexed thumbnail and caption rows that still need a caption "
            "or tags, without adding new thumbnails"
        ),
    )
    caption_previous_parser.add_argument(
        "--until-done",
        action="store_true",
        help="Keep captioning batches until nothing remains or the job deadline approaches",
    )
    caption_previous_parser.add_argument(
        "--shard",
        default=None,
        help="Caption only shard i/n of the backlog, e.g. 0/4 (for parallel jobs)",
    )
    caption_previous_parser.add_argument(
        "--limit",
        type=int,
        default=CAPTION_PREVIOUS_LIMIT,
        help="Caption at most this many unfinished thumbnails this run",
    )

    sub.add_parser(
        "test-keys",
        help="Ping every configured caption API key once and report status per key",
    )

    caption_uncaptioned_parser = sub.add_parser(
        "caption-uncaptioned",
        help=(
            "Caption only indexed thumbnails that are not fully captioned. "
            "Skips rows that already have a caption and tags. Does not add new thumbnails."
        ),
    )
    caption_uncaptioned_parser.add_argument(
        "--until-done",
        action="store_true",
        help="Keep captioning batches until nothing remains or the job deadline approaches",
    )
    caption_uncaptioned_parser.add_argument(
        "--shard",
        default=None,
        help="Caption only shard i/n of the backlog, e.g. 0/4 (for parallel jobs)",
    )
    caption_uncaptioned_parser.add_argument(
        "--limit",
        type=int,
        default=CAPTION_PREVIOUS_LIMIT,
        help="Caption at most this many not-fully-captioned thumbnails this run",
    )

    shorts_parser = sub.add_parser(
        "backfill-shorts",
        help="Fill is_short on existing rows after captioning finishes. Does not rebuild the index.",
    )
    shorts_parser.add_argument("--force", action="store_true", help="Recheck rows that already have is_short")

    handles_parser = sub.add_parser(
        "backfill-handles",
        help=(
            "Fill channel_handle on existing rows by channel ID. "
            "Does not search by display name, delete rows, or rebuild the index."
        ),
    )
    handles_parser.add_argument(
        "--force",
        action="store_true",
        help="Look up handles again for rows that already have one",
    )

    prune_parser = sub.add_parser(
        "prune-non-english",
        help="Delete non-English channels and thumbnails from the index (favorite channels are always kept)",
    )
    prune_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be deleted without writing to the index",
    )

    sub.add_parser("stats", help="Print index stats")
    recall_parser = sub.add_parser("recall-index", help="Compare indexed vector search with exact search")
    recall_parser.add_argument("--sample-size", type=int, default=20)
    recall_parser.add_argument("--k", type=int, default=10)

    eval_parser = sub.add_parser(
        "eval-relevance", help="Score search against the judged relevance golden set"
    )
    eval_parser.add_argument("--file", default=None, help="Golden set JSON (default evals/relevance.json)")
    eval_parser.add_argument("--k", type=int, default=36)

    args = parser.parse_args(argv)

    if args.command == "test-keys":
        from thumbnail_search.caption import test_provider_keys

        results = test_provider_keys()
        failed = [r for r in results if r.get("status") not in (200, "not configured")]
        print(f"{len(results) - len(failed)}/{len(results)} checks ok")
        return 1 if failed else 0

    if args.command == "discover-channels":
        from thumbnail_search.config import DISCOVER_MIN_SUBSCRIBERS
        from thumbnail_search.discover import discover_channels

        summary = discover_channels(
            count=args.count,
            min_subscribers=(
                args.min_subscribers if args.min_subscribers is not None else DISCOVER_MIN_SUBSCRIBERS
            ),
        )
        print(json.dumps(summary, indent=2))
        print(summary["result_summary"])
        _write_job_summary("Discover channels", summary)
        return 0

    from thumbnail_search.store import StorageConfigError, validate_storage_config

    try:
        validate_storage_config()
    except StorageConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if args.command == "index":
        from thumbnail_search.pipeline import build_index

        summary = build_index(
            target=args.target,
            min_videos_per_channel=args.min_videos,
            overwrite=args.overwrite,
        )
        print(json.dumps(summary, indent=2))
        return 0

    if args.command == "serve":
        import uvicorn

        uvicorn.run("thumbnail_search.api:app", host=args.host, port=args.port, reload=False)
        return 0

    if args.command == "search":
        from thumbnail_search.search import search_text

        print(json.dumps(search_text(args.query, limit=args.limit, sort=args.sort), indent=2))
        return 0

    if args.command == "similar":
        from thumbnail_search.search import search_similar

        print(json.dumps(search_similar(args.video_id, limit=args.limit), indent=2))
        return 0

    if args.command == "caption":
        from thumbnail_search.pipeline import caption_indexed_thumbnails

        print(json.dumps(caption_indexed_thumbnails(force=args.force, limit=args.limit), indent=2))
        return 0

    if args.command == "tag":
        from thumbnail_search.pipeline import tag_indexed_thumbnails

        print(json.dumps(tag_indexed_thumbnails(force=args.force, limit=args.limit), indent=2))
        return 0

    if args.command == "redo-captions":
        from thumbnail_search.pipeline import redo_reasoning_captions

        print(json.dumps(redo_reasoning_captions(), indent=2))
        return 0

    if args.command == "resolve-favorites":
        from thumbnail_search.favorites import resolve_favorites

        print(json.dumps(resolve_favorites(), indent=2))
        return 0

    if args.command == "update-rss":
        from thumbnail_search.rss import run_rss_loop, update_from_rss

        if args.loop:
            run_rss_loop(args.interval_hours, limit=args.limit)
            return 0
        try:
            summary = update_from_rss(limit=args.limit)
            print(json.dumps(summary, indent=2))
            if summary.get("result_summary"):
                print(summary["result_summary"])
        except Exception as exc:
            from thumbnail_search.store import StorageConfigError

            if isinstance(exc, StorageConfigError):
                print(str(exc), file=sys.stderr)
                return 2
            raise
        return 0

    if args.command == "add-thumbnails":
        from thumbnail_search.rss import add_new_thumbnails

        try:
            summary = add_new_thumbnails(limit=args.limit)
            print(json.dumps(summary, indent=2))
            print(summary["result_summary"])
            _write_job_summary("Add new thumbnails", summary)
        except Exception as exc:
            from thumbnail_search.store import StorageConfigError

            if isinstance(exc, StorageConfigError):
                print(str(exc), file=sys.stderr)
                return 2
            raise
        return 0

    if args.command == "backfill-thumbnails":
        from thumbnail_search.backfill import backfill_thumbnails

        try:
            summary = backfill_thumbnails(limit=args.limit, per_channel=args.per_channel)
            print(json.dumps(summary, indent=2))
            print(summary["result_summary"])
            _write_job_summary("Backfill thumbnails", summary)
        except Exception as exc:
            from thumbnail_search.store import StorageConfigError

            if isinstance(exc, StorageConfigError):
                print(str(exc), file=sys.stderr)
                return 2
            raise
        return 0

    if args.command == "caption-previous":
        from thumbnail_search.pipeline import caption_previous_thumbnails

        try:
            summary = caption_previous_thumbnails(limit=args.limit, until_done=args.until_done, shard=_parse_shard(args.shard))
            print(json.dumps(summary, indent=2))
            print(summary["result_summary"])
            _write_job_summary("Caption previous thumbnails", summary)
        except Exception as exc:
            from thumbnail_search.store import StorageConfigError

            if isinstance(exc, StorageConfigError):
                print(str(exc), file=sys.stderr)
                return 2
            raise
        return 0

    if args.command == "caption-uncaptioned":
        from thumbnail_search.pipeline import caption_uncaptioned_thumbnails

        try:
            summary = caption_uncaptioned_thumbnails(limit=args.limit, until_done=args.until_done, shard=_parse_shard(args.shard))
            print(json.dumps(summary, indent=2))
            print(summary["result_summary"])
            _write_job_summary("Caption uncaptioned thumbnails", summary)
        except Exception as exc:
            from thumbnail_search.store import StorageConfigError

            if isinstance(exc, StorageConfigError):
                print(str(exc), file=sys.stderr)
                return 2
            raise
        return 0

    if args.command == "backfill-shorts":
        from thumbnail_search.shorts import backfill_is_short, format_shorts_summary

        summary = backfill_is_short(force=args.force)
        print(json.dumps(summary, indent=2))
        print(format_shorts_summary(summary))
        return 0

    if args.command == "backfill-handles":
        from thumbnail_search.handles import backfill_channel_handles, format_handles_summary

        summary = backfill_channel_handles(force=args.force)
        print(json.dumps(summary, indent=2))
        print(format_handles_summary(summary))
        return 0

    if args.command == "prune-non-english":
        from thumbnail_search.prune import prune_non_english

        try:
            summary = prune_non_english(dry_run=args.dry_run)
            print(json.dumps(summary, indent=2))
            print(summary["result_summary"])
        except Exception as exc:
            from thumbnail_search.store import StorageConfigError

            if isinstance(exc, StorageConfigError):
                print(str(exc), file=sys.stderr)
                return 2
            raise
        return 0

    if args.command == "stats":
        from thumbnail_search.store import stats

        print(json.dumps(stats(), indent=2))
        return 0

    if args.command == "eval-relevance":
        from thumbnail_search.relevance_eval import evaluate, load_eval_set
        from thumbnail_search.search import search_text

        result = evaluate(load_eval_set(args.file), search_text, k=args.k)
        print(json.dumps(result, indent=2))
        return 0

    if args.command == "recall-index":
        from thumbnail_search.store import recall_at_k

        print(json.dumps(recall_at_k(sample_size=args.sample_size, k=args.k), indent=2))
        return 0

    parser.error(f"Unknown command {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
