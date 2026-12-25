"""A short, personal narrative of the guidance, written by a model and checked.

The report already says everything, as figures, flags and steps. What a
borrower often wants on top is three or four sentences in plain words: "can I
do this, what should I watch, which one". A model writes that well, and is
trusted with nothing else.

It is given only the report's numbered facts -- no agreement, no regulation,
no question it could answer from memory -- and told to cite a fact after every
sentence. The narrative then goes through the same verifier as a chat answer,
with each fact standing in for a passage: a sentence that cites nothing, or
states a figure its fact does not contain, is removed. If the model is slow,
down, or not configured, there is simply no narrative; the report stands on
its own.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass, field

from app.core.contracts import (
    Chunk,
    Citation,
    LLMMessage,
    LLMProvider,
    RetrievedPassage,
    SourceKind,
)
from app.rag.verify import verify

logger = logging.getLogger(__name__)

NARRATE_SYSTEM = """You are FinX, giving a borrower personalised guidance on a loan decision.

Rules you must follow exactly:
- Use only the numbered facts below. FinX computed them from the borrower's own figures and
  quoted them from the loan agreements. Say nothing the facts do not contain.
- End every sentence with the number of the fact it relies on in square brackets, like [3].
  A sentence without one will be deleted.
- Copy every rupee amount, percentage and number of months exactly as a fact writes it.
  Never calculate, round, convert or invent a figure. "₹21,247" stays "₹21,247".
- Speak to the borrower as "you". Plain English, no jargon.
- Write 5 to 7 short sentences: the overall verdict and its main reason; the biggest risk to
  watch; which option suits them best and why, when there is more than one; and what to check
  or negotiate before signing.
- You may recommend a course of action, framed as guidance based on the figures given."""

NARRATE_TIMEOUT_SECONDS = 60.0
FIRST_TOKEN_TIMEOUT_SECONDS = 25.0


@dataclass
class Narrative:
    text: str = ""
    stripped: list[str] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    error: str | None = None


# Models cite "[2, 5]", "[Fact 3]" or "[3 and 4]" as often as "[2][5]". The
# verifier reads only the last form, and would delete a correctly cited
# sentence for its punctuation.
_LOOSE_CITATION = re.compile(
    r"\[\s*(?:facts?\s*)?(\d+(?:\s*(?:,|;|and|&)\s*(?:facts?\s*)?\d+)*)\s*\]", re.I
)


def normalise_citations(text: str) -> str:
    text = text.replace("**", "")
    return _LOOSE_CITATION.sub(
        lambda m: "".join(f"[{n}]" for n in re.findall(r"\d+", m.group(1))), text
    )


def _fact_passages(facts: list[str]) -> list[RetrievedPassage]:
    passages = []
    for number, fact in enumerate(facts, start=1):
        chunk_id = f"fact-{number}"
        passages.append(
            RetrievedPassage(
                chunk=Chunk(
                    chunk_id=chunk_id,
                    document_id="advisor",
                    version=1,
                    ordinal=number - 1,
                    text=fact,
                    content_hash=hashlib.sha256(fact.encode()).hexdigest(),
                    source_kind=SourceKind.USER_DOCUMENT,
                    citation=Citation(
                        chunk_id=chunk_id,
                        source_kind=SourceKind.USER_DOCUMENT,
                        document_id="advisor",
                        version=1,
                        title="FinX calculation",
                    ),
                ),
                score=1.0,
            )
        )
    return passages


def build_messages(facts: list[str], question: str = "") -> list[LLMMessage]:
    numbered = "\n".join(f"[{n}] {fact}" for n, fact in enumerate(facts, start=1))
    ask = question.strip() or "Should I take this loan, and which option suits me best?"
    return [
        LLMMessage(role="system", content=NARRATE_SYSTEM + "\n\nFacts:\n" + numbered),
        LLMMessage(role="user", content=ask),
    ]


async def narrate(
    facts: list[str],
    *,
    provider: LLMProvider,
    question: str = "",
    timeout: float = NARRATE_TIMEOUT_SECONDS,
    first_token_timeout: float = FIRST_TOKEN_TIMEOUT_SECONDS,
) -> Narrative:
    """Write and verify the narrative. Never raises; failure is reported in ``error``."""
    result = Narrative(provider=provider.name, model=provider.model)

    # The quoting provider has nothing to add: it would repeat the facts.
    if provider.name == "extractive":
        result.error = "no language model is configured, so the guidance above is shown as computed"
        return result
    if not facts:
        result.error = "there were no findings to summarise"
        return result

    # Streamed and collected rather than one blocking call: a healthy model
    # that is merely slow to finish should not be mistaken for a dead one, so
    # the short limit applies to the first token and the long one to the whole.
    draft: list[str] = []

    async def collect() -> None:
        stream = provider.stream(
            build_messages(facts, question), temperature=0.2, max_tokens=500
        ).__aiter__()
        draft.append(await asyncio.wait_for(stream.__anext__(), timeout=first_token_timeout))
        async for delta in stream:
            draft.append(delta)

    try:
        await asyncio.wait_for(collect(), timeout=timeout)
    except StopAsyncIteration:
        pass
    except TimeoutError:
        if not draft:
            result.error = (
                f"the language model did not start answering within {first_token_timeout:.0f} "
                "seconds"
            )
            return result
        logger.info("advisor narrative cut off at %.0fs; verifying what arrived", timeout)
    except Exception as exc:  # a hosted model failing must not fail the report
        logger.warning("advisor narrative failed: %s", exc)
        result.error = str(exc) or type(exc).__name__
        return result

    checked = verify(normalise_citations("".join(draft)), _fact_passages(facts), question=question)
    result.text = checked.text
    result.stripped = checked.stripped
    if not checked.text.strip():
        result.error = "every sentence the model wrote was removed by the fact check"
    return result
