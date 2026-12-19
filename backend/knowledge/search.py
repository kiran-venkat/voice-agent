"""Search CLI: print the top-k chunks for a question (vector search only).

    cd backend && PYTHONPATH=. .venv/bin/python -m knowledge.search "how much is physio" [-k 5]
"""
import argparse
import asyncio
import logging
import textwrap

from config import settings
from knowledge.chunking import STRATEGIES
from knowledge.retrieve import vector_search_timed

logger = logging.getLogger(__name__)


async def _main(args: argparse.Namespace) -> None:
    """Run one search and log the results as a readable listing."""
    from database.session import engine

    engine.sync_engine.echo = False
    try:
        result = await vector_search_timed(args.question, args.k, args.strategy)
    finally:
        await engine.dispose()
    logger.info("Q: %s", args.question)
    for rank, hit in enumerate(result.hits, start=1):
        eff = hit.effective_date.isoformat() if hit.effective_date else "-"
        logger.info(
            "%d. score=%.4f  %s  v%d  eff=%s\n   heading: %s\n%s",
            rank, hit.score, hit.source_path, hit.version, eff, hit.heading_path or "-",
            textwrap.indent(textwrap.shorten(hit.text, width=args.width, placeholder=" …"), "   "),
        )
    t = result.timings_ms
    logger.info("timings: embed=%.1fms vector=%.1fms total=%.1fms (first query includes model load)",
                t["embed"], t["vector"], t["total"])


def main() -> None:
    """Parse CLI args and run the search."""
    parser = argparse.ArgumentParser(description="Vector search over the clinic knowledge base.")
    parser.add_argument("question")
    parser.add_argument("-k", type=int, default=settings.retrieval_top_k)
    parser.add_argument("--strategy", choices=sorted(STRATEGIES), help="default: settings.retrieval_strategy")
    parser.add_argument("--width", type=int, default=300, help="characters of chunk text to show")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    logging.getLogger(__name__).setLevel(logging.INFO)
    asyncio.run(_main(args))


if __name__ == "__main__":
    main()
