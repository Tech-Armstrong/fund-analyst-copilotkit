"""
===============================================================================
Hybrid Chat Memory for the Conversation Control Layer
===============================================================================

Provides a HybridChatMessageHistory that:
- Keeps the last N messages in full (the "buffer")
- Summarizes older messages into a compressed summary
- Feeds both summary + buffer to the LLM for context

This is imported by conversation_control_layer.py and app.py.
No code executes on import.
"""

import os
from dotenv import load_dotenv

load_dotenv()

from pydantic import SecretStr
from langchain_openai import AzureChatOpenAI
from langchain_core.chat_history import InMemoryChatMessageHistory
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage


# ============================================================
# LLM CONFIGURATION
# ============================================================

AZURE_API_KEY = os.getenv("AZURE_API_KEY", "")
AZURE_API_BASE = os.getenv("AZURE_API_BASE", "")
AZURE_API_VERSION = os.getenv("AZURE_API_VERSION", "")
AZURE_DEPLOYMENT_NAME = os.getenv("AZURE_DEPLOYMENT_NAME", "")

llm = AzureChatOpenAI(
    azure_endpoint=AZURE_API_BASE,
    azure_deployment=AZURE_DEPLOYMENT_NAME,
    api_version=AZURE_API_VERSION,
    api_key=SecretStr(AZURE_API_KEY),
)

GRAPHDB_AZURE_API_KEY = os.getenv("GRAPHDB_AZURE_API_KEY", "")
GRAPHDB_AZURE_API_BASE = os.getenv("GRAPHDB_AZURE_API_BASE", "")
GRAPHDB_AZURE_API_VERSION = os.getenv("GRAPHDB_AZURE_API_VERSION", "")
GRAPHDB_AZURE_DEPLOYMENT_NAME = os.getenv("GRAPHDB_AZURE_DEPLOYMENT_NAME", "")

summary_llm = AzureChatOpenAI(
    azure_endpoint=GRAPHDB_AZURE_API_BASE,
    azure_deployment=GRAPHDB_AZURE_DEPLOYMENT_NAME,
    api_version=GRAPHDB_AZURE_API_VERSION,
    api_key=SecretStr(GRAPHDB_AZURE_API_KEY),
)


# ============================================================
# HYBRID CHAT MESSAGE HISTORY
# ============================================================

class HybridChatMessageHistory(InMemoryChatMessageHistory):
    """
    Hybrid memory: summarize old messages, keep recent ones in full.

    How it works:
    - Messages accumulate normally up to max_messages
    - Once exceeded, older messages are summarized
    - After first summarization, summarization runs whenever buffer exceeds buffer_size
    """

    def __init__(self, llm, buffer_size: int = 6, max_messages: int = 10):
        super().__init__()

        self._llm = llm
        self._buffer_size = buffer_size
        self._max_messages = max_messages

        self._summary = ""
        self._has_summarized = False

    def add_messages(self, messages):
        """Add messages and apply hybrid summarization if needed."""
        super().add_messages(messages)

        if not self._has_summarized:

            trigger = len(self.messages) > self._max_messages

        else:

            buffer_messages = [
                m for m in self.messages if not isinstance(m, SystemMessage)
            ]

            trigger = len(buffer_messages) > self._buffer_size

        if trigger:

            messages_to_summarize = self.messages[:-self._buffer_size]

            summary_prompt = (
                f"Previous summary: {self._summary}\n\n"
                f"New messages to incorporate:\n"
                f"{self._format_messages(messages_to_summarize)}\n\n"
                f"Create a concise summary preserving:\n"
                f"- Fund names, tickers, and specific numbers mentioned\n"
                f"- User preferences and decisions made\n"
                f"- Key analysis results and comparisons\n"
                f"- Any corrections the user made\n"
                f"- Tasks that were started, completed, or cancelled\n"
                f"Keep it factual and compact."
            )

            try:

                summary_response = self._llm.invoke(summary_prompt)
                self._summary = summary_response.content

            except Exception as e:

                print(f"⚠️ Summarization failed: {e}")
                self._summary = self._format_messages(messages_to_summarize[-4:])

            self.messages = [
                SystemMessage(content=f"Previous conversation summary: {self._summary}")
            ] + self.messages[-self._buffer_size:]

            self._has_summarized = True

    def _format_messages(self, messages):
        """Format messages into readable text for the summarizer."""
        formatted = []

        for msg in messages:

            if isinstance(msg, SystemMessage):

                if msg.content.startswith("Previous conversation summary:"):
                    formatted.append(f"[Earlier summary]: {msg.content[30:200]}...")

                else:
                    formatted.append(f"[System]: {msg.content}")

            elif isinstance(msg, HumanMessage):

                formatted.append(f"User: {msg.content}")

            else:

                content = msg.content

                if len(content) > 500:
                    content = content[:500] + "..."

                formatted.append(f"Assistant: {content}")

        return "\n".join(formatted)

    def get_summary(self) -> str:
        """Return the current summary (for debugging/display)."""
        return self._summary

    def get_buffer_messages(self) -> list:
        """Return only the recent buffer messages (excluding summary)."""
        return [m for m in self.messages if not isinstance(m, SystemMessage)]

    def clear(self):
        """Reset memory completely."""
        self.messages = []
        self._summary = ""
        self._has_summarized = False


# ============================================================
# SESSION STORE (for multi-session support)
# ============================================================

_store = {}


def get_session_memory(session_id: str, mem_llm=None,
                       buffer_size: int = 6,
                       max_messages: int = 10) -> HybridChatMessageHistory:
    """
    Get or create a HybridChatMessageHistory for a session.
    """

    if session_id not in _store:

        _store[session_id] = HybridChatMessageHistory(
            mem_llm or summary_llm,
            buffer_size=buffer_size,
            max_messages=max_messages,
        )

    return _store[session_id]


# ============================================================
# NO TEST CODE RUNS ON IMPORT
# ============================================================

if __name__ == "__main__":

    print("=" * 60)
    print("TESTING HYBRID MEMORY")
    print("=" * 60)

    test_memory = HybridChatMessageHistory(
        summary_llm, buffer_size=4, max_messages=6
    )

    topics = [
        ("user", "Let's analyze Parag Parikh Flexi Cap Fund. AUM is 75,000 Cr."),
        ("assistant", "Parag Parikh Flexi Cap has AUM of ₹75,000 Cr. What would you like to analyze?"),
        ("user", "Its 3-year alpha is 4.2 and beta is 0.85."),
        ("assistant", "Noted — alpha 4.2, beta 0.85. Good risk-adjusted returns."),
        ("user", "It has 25% foreign equity exposure including Alphabet and Microsoft."),
        ("assistant", "25% foreign equity with Alphabet and Microsoft. Unique diversification."),
        ("user", "Compare with Quant Flexi Cap Fund with beta 1.1 and alpha 6.5."),
        ("assistant", "Quant Flexi Cap: higher alpha (6.5) but also higher beta (1.1)."),
        ("user", "Which fund had lower beta?"),
    ]

    for role, content in topics:

        if role == "user":
            test_memory.add_messages([HumanMessage(content=content)])

        else:
            test_memory.add_messages([AIMessage(content=content)])

    print(f"\nTotal messages in memory: {len(test_memory.messages)}")
    print(f"Summary exists: {bool(test_memory.get_summary())}")

    print("\n--- Memory State ---")

    for msg in test_memory.messages:

        if isinstance(msg, SystemMessage):
            print(f"\n[SUMMARY]: {msg.content[:300]}...")

        elif isinstance(msg, HumanMessage):
            print(f"[User]: {msg.content}")

        else:
            print(f"[Assistant]: {msg.content[:150]}...")

    print("\n✅ Memory test complete!")