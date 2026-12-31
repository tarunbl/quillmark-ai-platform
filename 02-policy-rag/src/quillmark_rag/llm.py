"""The one place P2 calls Claude (design §3, Answerer).

Where it fits: the Answerer calls llm(system, user) and gets text back.
Tests pass a fake instead, so they never call the API or cost money.

Key concepts:
- No tools are ever passed. The Answerer can only write text, so an instruction
  hidden in a document can't make it DO anything (NFR-7).
- A short timeout: if Claude is slow or down, staff get a clear "unavailable"
  message instead of a frozen screen (design §6, risk 6).
- Token usage of the last call is kept on the object, so the trace and the eval
  can report cost per answer (NFR-6).
- The token limit covers Claude's hidden thinking AND the answer. If a reply is cut
  off at the limit, we raise ReplyTooLong instead of returning a partial or empty
  reply, so it can't be mistaken for "the documents don't answer this" (Dec 2 fix).
- PROD: before go-live this moves to Claude on AWS Bedrock in Quillmark's own
  account (Grace, requirements Q8). Only this file changes.
"""

import os

MODEL = os.environ.get("QUILLMARK_RAG_MODEL", "claude-haiku-5-5")
TIMEOUT_SECONDS = 10
MAX_TOKENS = 1500  # thinking + answer; was 600 until Dec 2, when thinking alone used it all (eval p2-003)


class ReplyTooLong(Exception):
    """Claude hit MAX_TOKENS before finishing. The Answerer reports this as "too_long".

    # NOTE: same idea as the round limit in P1's loop.py: when you hit a limit,
    # say so plainly. Treating a cut-off reply as "no answer" hid this bug in the
    # first eval (the logs said "no_answer" when the real reason was "ran out of room").
    """


class AnthropicLLM:
    """Callable as llm(system, user) -> text. One instance per process.

    # PROD: last_usage is per instance, fine for one request at a time; a server
    # handling calls in parallel should return usage with the text instead.
    """

    def __init__(self, model: str = MODEL, max_tokens: int = MAX_TOKENS, api_key: str | None = None):
        self.model = model
        self.max_tokens = max_tokens
        self.last_usage: dict | None = None
        self._api_key = api_key  # the P1 server passes its own; None = ANTHROPIC_API_KEY (evals, scripts)
        self._client = None

    def __call__(self, system: str, user: str) -> str:
        if self._client is None:
            import anthropic  # imported here so tests never need it

            self._client = anthropic.Anthropic(api_key=self._api_key, timeout=TIMEOUT_SECONDS, max_retries=0)
        reply = self._client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            # no `tools=` on purpose (NFR-7)
        )
        self.last_usage = {"input_tokens": reply.usage.input_tokens, "output_tokens": reply.usage.output_tokens}
        if reply.stop_reason == "max_tokens":
            # PROD: the trace records reason "too_long"; if it shows up, raise MAX_TOKENS.
            raise ReplyTooLong(f"reply cut off at {self.max_tokens} tokens")
        return "".join(block.text for block in reply.content if block.type == "text")
