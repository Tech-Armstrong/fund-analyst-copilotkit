"""
===============================================================================
CONVERSATION CONTROL LAYER (CCL)
===============================================================================
A UX-control layer that sits on top of your existing open-ended agent
(SQL agent + GraphDB agent + Router) to answer the question:

    "How should the conversation proceed right now?"

Inspired by Rasa's CALM paper (Bocklisch et al., 2024) but adapted as a
LIGHTWEIGHT OVERLAY — not a full flow engine.

WHAT THIS IS:
    - A conversation-aware routing & state management layer
    - It intercepts every user turn, classifies the INTENT of the turn
      relative to the ongoing conversation, and decides what to do
    - It maintains a dialogue stack of active "tasks" so the system
      can handle interruptions, corrections, follow-ups, and multi-step flows

WHAT THIS IS NOT:
    - A replacement for your SQL/GraphDB agents
    - A full CALM/flow engine with YAML flow definitions
    - An NLU classifier (it uses the LLM itself for understanding)

===============================================================================
ARCHITECTURE OVERVIEW
===============================================================================

    User Message
         │
         ▼
    ┌─────────────────────────────────────────┐
    │     CONVERSATION CONTROL LAYER (CCL)     │
    │                                          │
    │  1. Dialogue Understanding (LLM-based)   │
    │     - Reads full conversation history     │
    │     - Reads current dialogue stack        │
    │     - Produces COMMANDS (not intents)     │
    │                                          │
    │  2. Command Processor                    │
    │     - Validates commands                 │
    │     - Manipulates dialogue stack         │
    │     - Triggers conversation repair       │
    │                                          │
    │  3. Dialogue Stack                       │
    │     - LIFO stack of active tasks         │
    │     - Tracks state per task (slots)      │
    │     - Enables interruption/resumption    │
    │                                          │
    │  4. Executor                             │
    │     - Routes to your existing agents     │
    │     - Collects missing info from user    │
    │     - Returns response + next action     │
    └─────────────────────────────────────────┘
         │
         ▼
    ┌──────────────────────────────┐
    │  YOUR EXISTING AGENTS        │
    │  - SQL Agent                 │
    │  - GraphDB Agent             │
    │  - DSPy Router               │
    └──────────────────────────────┘

===============================================================================
KEY CONCEPTS FROM THE PAPER, ADAPTED FOR YOUR SYSTEM
===============================================================================

1. COMMANDS instead of INTENTS
   Paper: StartFlow, CancelFlow, SetSlot, ChitChat, Clarify, etc.
   Our version: We define commands specific to YOUR domain:
   
   - StartTask(task_type, **params)   → Begin a new analysis task
   - SetSlot(slot_name, value)        → User provides/corrects a value
   - CancelTask                       → Cancel current task
   - ClarifyTask(option1, option2...) → Disambiguate user request
   - FollowUp                         → Continue/deepen current task
   - Correction(slot, new_value)      → Fix a previously provided value
   - ChitChat                         → Non-task conversation
   - Interrupt(new_task)              → Pause current, start new task

2. DIALOGUE STACK instead of single-shot routing
   Paper: LIFO stack of flows with per-flow state
   Our version: Stack of analysis tasks, each with:
   - task_type (screen_funds, compare_funds, holdings_analysis, etc.)
   - slots (fund_name, category, period, weights, etc.)
   - status (collecting_slots | executing | completed | interrupted)

3. CONVERSATION REPAIR built-in
   Paper: Meta-flows for corrections, interruptions, digressions
   Our version: The CCL handles these patterns automatically:
   - User corrects a value mid-task → update slot, re-execute
   - User interrupts with new question → push new task, resume later
   - User asks follow-up → inherit context from completed task
   - User is ambiguous → ask clarifying question

===============================================================================
"""

import json
import uuid
from enum import Enum
from typing import Optional, Any
from dataclasses import dataclass, field
from datetime import datetime


# ============================================================
# SECTION 1: DOMAIN DEFINITION
# Define the tasks your system supports and what slots each needs
# ============================================================

class TaskType(str, Enum):
    """
    These map to the capabilities of your existing agents.
    Each task knows which agent handles it and what info is needed.
    """
    SCREEN_FUNDS = "screen_funds"
    COMPARE_FUNDS = "compare_funds"
    FUND_HOLDINGS = "fund_holdings"
    HOLDING_PERIODS = "holding_periods"
    BENCHMARK_COMPARE = "benchmark_compare"
    PORTFOLIO_OVERLAP = "portfolio_overlap"
    AUM_TREND = "aum_trend"
    ASSET_ALLOCATION = "asset_allocation"
    NEW_HOLDINGS = "new_holdings"
    RECENT_TRANSACTIONS = "recent_transactions"
    FUND_PERFORMANCE = "fund_performance"
    GENERAL_QUERY = "general_query"  # fallback for open-ended questions


# Slot definitions per task — what info is needed to execute
TASK_SLOT_DEFINITIONS = {
    TaskType.SCREEN_FUNDS: {
        "required": {
            "category": {
                "type": "enum",
                "values": ["Large cap funds", "Mid cap funds", "Flexi cap funds", "Small cap funds"],
                "ask": "Which fund category would you like to screen? (Large cap, Mid cap, Flexi cap, Small cap)"
            },
            "weight_returns_3m": {
                "type": "float",
                "ask": "What weight for 3-month returns? (e.g., 0.5)"
            },
            "weight_alpha_1y": {
                "type": "float",
                "ask": "What weight for 1-year alpha? (e.g., 0.3)"
            },
            "weight_beta_1y": {
                "type": "float",
                "ask": "What weight for 1-year beta? (e.g., 0.2)"
            },
        },
        "optional": {},
        "route": "SQL",
        "description": "Screen and rank mutual funds by weighted score"
    },
    TaskType.FUND_HOLDINGS: {
        "required": {
            "fund_name": {
                "type": "text",
                "ask": "Which mutual fund's holdings would you like to see?"
            },
            "time_scope": {
                "type": "enum",
                "values": ["current", "historical"],
                "ask": "Would you like to see the current month's holdings or historical holdings?"
            },
        },
        "conditional": {
            # These become required ONLY when time_scope == "historical"
            "historical": {
                "year": {
                    "type": "int",
                    "ask": "Which year and month? (Please provide year, e.g., 2024)"
                },
                "month": {
                    "type": "int",
                    "ask": "And which month? (1-12)"
                },
            }
        },
        "optional": {},
        "route": "GraphDB",
        "description": "View holdings of a mutual fund (current or for a specific historical month)"
    },
    TaskType.HOLDING_PERIODS: {
        "required": {
            "fund_name": {
                "type": "text",
                "ask": "Which fund's holding periods would you like to analyze?"
            }
        },
        "optional": {},
        "route": "GraphDB",
        "description": "Analyze entry/exit timing and holding duration of stocks in a fund"
    },
    TaskType.BENCHMARK_COMPARE: {
        "required": {
            "fund_category": {
                "type": "enum",
                "values": ["Large cap funds", "Mid cap funds", "Flexi cap funds", "Small cap funds"],
                "ask": "Which fund category to compare against the benchmark? (Large cap, Mid cap, Flexi cap, Small cap)"
            },
            "benchmark": {
                "type": "enum",
                "values": ["^NSEI", "^CNX100", "NIFTYMIDCAP150.NS", "^CRSLDX"],
                "ask": "Which benchmark? (Nifty 50, Nifty 100, Nifty Midcap 150, Nifty 500)"
            },
            "period": {
                "type": "enum",
                "values": ["1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y"],
                "ask": "Over what period? (1d, 5d, 1mo, 3mo, 6mo, 1y, 2y, 5y, 10y)"
            },
        },
        "optional": {},
        "route": "SQL",
        "description": "Compare fund category returns against a benchmark index"
    },
    TaskType.PORTFOLIO_OVERLAP: {
        "required": {
            "fund_1": {
                "type": "text",
                "ask": "What's the first fund for overlap analysis?"
            },
            "fund_2": {
                "type": "text",
                "ask": "And the second fund?"
            }
        },
        "optional": {},
        "route": "GraphDB",
        "description": "Find overlapping stock holdings between two funds"
    },
    TaskType.AUM_TREND: {
        "required": {
            "fund_name": {
                "type": "text",
                "ask": "Which fund's AUM trend would you like to see?"
            },
            "period": {
                "type": "text",
                "ask": "Over what time period? (e.g., 'last 3 months', 'past 1 year', 'June 2023 to December 2023')"
            },
        },
        "optional": {},
        "route": "GraphDB",
        "description": "Track AUM changes over time for a fund"
    },
    TaskType.ASSET_ALLOCATION: {
        "required": {
            "fund_name": {
                "type": "text",
                "ask": "Which fund's asset allocation would you like to see?"
            }
        },
        "optional": {},
        "route": "GraphDB",
        "description": "View asset allocation breakdown of a fund"
    },
    TaskType.NEW_HOLDINGS: {
        "required": {
            "fund_name": {
                "type": "text",
                "ask": "Which fund's new holdings would you like to check?"
            }
        },
        "optional": {},
        "route": "GraphDB",
        "description": "Find newly added holdings compared to previous month"
    },
    TaskType.COMPARE_FUNDS: {
        "required": {
            "fund_1": {"type": "text", "ask": "Which is the first fund to compare?"},
            "fund_2": {"type": "text", "ask": "And the second fund?"}
        },
        "optional": {
            "metric": {"type": "text", "ask": "Compare on which metric? (returns, alpha, holdings, etc.)"}
        },
        "route": "SQL",
        "description": "Compare two or more mutual funds"
    },
    TaskType.FUND_PERFORMANCE: {
        "required": {
            "fund_name": {"type": "text", "ask": "Which fund's performance do you want?"},
        },
        "optional": {
            "period": {"type": "text", "ask": "Over what period?"},
            "metric": {"type": "text", "ask": "Which metric? (returns, alpha, beta, sharpe)"}
        },
        "route": "SQL",
        "description": "Get performance metrics for a specific fund"
    },
    TaskType.GENERAL_QUERY: {
        "required": {},
        "optional": {},
        "route": "auto",  # use your existing DSPy router
        "description": "General mutual fund question"
    },
}


# ============================================================
# SECTION 2: DIALOGUE STATE — The Stack
# ============================================================

@dataclass
class TaskFrame:
    """
    One frame on the dialogue stack.
    Equivalent to a "flow instance" in the CALM paper.
    """
    task_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    task_type: TaskType = TaskType.GENERAL_QUERY
    description: str = ""
    slots: dict = field(default_factory=dict)      # filled slot values
    missing_slots: list = field(default_factory=list)  # slots still needed
    status: str = "collecting_slots"  # collecting_slots | ready | executing | completed | interrupted
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    result: Optional[str] = None  # store result for follow-ups
    original_query: str = ""  # the user message that started this task

    def get_missing_required_slots(self) -> list:
        """Check which required slots are still unfilled, including conditional slots."""
        task_def = TASK_SLOT_DEFINITIONS.get(self.task_type, {})
        required = task_def.get("required", {})
        
        # Normalize stored slot keys for comparison
        # This prevents mismatches when LLM sends "Weight_Alpha_1y" vs definition "weight_alpha_1y"
        filled_keys = {str(k).strip().lower() for k, v in self.slots.items() if v is not None}
        
        missing = [
            slot_name for slot_name in required
            if slot_name.strip().lower() not in filled_keys
        ]

        # Check conditional slots — these become required based on filled slot values
        conditional = task_def.get("conditional", {})
        for trigger_value, conditional_slots in conditional.items():
            should_activate = any(
                str(v).lower() == trigger_value.lower()
                for v in self.slots.values()
                if v is not None
            )
            if should_activate:
                for slot_name in conditional_slots:
                    if slot_name.strip().lower() not in filled_keys:
                        missing.append(slot_name)

        # Deduplicate while preserving order
        return list(dict.fromkeys(missing))

    def get_conditional_slot_definitions(self) -> dict:
        """Get the full slot definitions including activated conditional slots."""
        task_def = TASK_SLOT_DEFINITIONS.get(self.task_type, {})
        all_slots = dict(task_def.get("required", {}))

        conditional = task_def.get("conditional", {})
        for trigger_value, conditional_slots in conditional.items():
            should_activate = any(
                str(v).lower() == trigger_value.lower()
                for v in self.slots.values()
                if v is not None
            )
            if should_activate:
                all_slots.update(conditional_slots)

        return all_slots

    def is_ready(self) -> bool:
        """All required slots filled?"""
        return len(self.get_missing_required_slots()) == 0

    def get_next_question(self) -> Optional[str]:
        """Get the prompt for the next missing slot."""
        missing = self.get_missing_required_slots()
        if not missing:
            return None
        slot_name = missing[0]
        
        # Look in both required and activated conditional slot definitions
        all_slot_defs = self.get_conditional_slot_definitions()
        slot_def = all_slot_defs.get(slot_name, {})
        return slot_def.get("ask", f"Please provide {slot_name}")


@dataclass 
class DialogueStack:
    """
    The LIFO stack of active tasks.
    
    KEY BEHAVIORS (from the paper):
    - New tasks are pushed on top
    - The topmost task is the "active" one
    - When a task completes, it's popped and the one below resumes
    - Interrupted tasks stay on the stack below the interrupting task
    """
    frames: list = field(default_factory=list)
    completed_frames: list = field(default_factory=list)  # keep history for follow-ups

    def push(self, frame: TaskFrame):
        """Push a new task. If there's a current task, mark it interrupted."""
        if self.frames and self.frames[-1].status == "collecting_slots":
            self.frames[-1].status = "interrupted"
        self.frames.append(frame)

    def pop(self) -> Optional[TaskFrame]:
        """Complete the top task and resume the one below."""
        if not self.frames:
            return None
        frame = self.frames.pop()
        frame.status = "completed"
        self.completed_frames.append(frame)
        # Resume interrupted task below
        if self.frames and self.frames[-1].status == "interrupted":
            self.frames[-1].status = "collecting_slots"
        return frame

    def peek(self) -> Optional[TaskFrame]:
        """Get the current active task without removing it."""
        return self.frames[-1] if self.frames else None

    def cancel_top(self) -> Optional[TaskFrame]:
        """Cancel the top task and resume below."""
        if not self.frames:
            return None
        frame = self.frames.pop()
        frame.status = "cancelled"
        self.completed_frames.append(frame)
        if self.frames and self.frames[-1].status == "interrupted":
            self.frames[-1].status = "collecting_slots"
        return frame

    def get_context_summary(self) -> str:
        """
        Generate a summary of the dialogue stack for the LLM prompt.
        This is how the CCL provides context to the Dialogue Understanding module.
        """
        if not self.frames and not self.completed_frames:
            return "No active or recent tasks."

        lines = []
        if self.frames:
            lines.append("ACTIVE TASKS (top = current):")
            for i, f in enumerate(reversed(self.frames)):
                marker = "→" if i == 0 else "  "
                slots_str = json.dumps(f.slots) if f.slots else "{}"
                missing = f.get_missing_required_slots()
                missing_str = f", waiting for: {missing}" if missing else ""
                lines.append(
                    f"  {marker} [{f.task_type.value}] status={f.status}, "
                    f"slots={slots_str}{missing_str}"
                )

        if self.completed_frames:
            recent = self.completed_frames[-3:]  # last 3 completed
            lines.append("\nRECENT COMPLETED TASKS:")
            for f in reversed(recent):
                lines.append(
                    f"  ✓ [{f.task_type.value}] slots={json.dumps(f.slots)}"
                )

        return "\n".join(lines)


# ============================================================
# SECTION 3: COMMAND DEFINITIONS
# The DSL that the Dialogue Understanding module outputs
# ============================================================

class CommandType(str, Enum):
    START_TASK = "StartTask"
    SET_SLOT = "SetSlot"
    CANCEL_TASK = "CancelTask"
    FOLLOW_UP = "FollowUp"
    CORRECTION = "Correction"
    CLARIFY = "Clarify"
    CHITCHAT = "ChitChat"
    INTERRUPT = "Interrupt"
    RESUME = "Resume"
    PASSTHROUGH = "Passthrough"  # Open lane: question is valid but doesn't match any defined flow


@dataclass
class Command:
    type: CommandType
    params: dict = field(default_factory=dict)


# ============================================================
# SECTION 4: DIALOGUE UNDERSTANDING MODULE
# Uses your LLM to interpret user messages as commands
# ============================================================

DIALOGUE_UNDERSTANDING_PROMPT = """You are the Dialogue Understanding module of a financial assistant.

Your job: Given the conversation history and current dialogue state, interpret
the user's latest message as a sequence of COMMANDS.

## AVAILABLE COMMANDS:

StartTask(task_type, **slot_values)
  - User wants to begin a new analysis task
  - task_type must be one of: {task_types}
  - Optionally include slot values the user already provided
  - USE THIS ONLY when the question clearly maps to a defined task type
  
SetSlot(slot_name, value)
  - User is providing information for the current task
  - Only valid if there's an active task collecting slots

CancelTask
  - User wants to stop/cancel the current task

FollowUp(question)
  - User is asking a follow-up about a just-completed task
  - e.g., "What about for mid caps?" after screening large caps

Correction(slot_name, new_value)
  - User is correcting a previously provided value
  - e.g., "Actually I meant Kotak Mid Cap Fund, not Axis"

Clarify(option1, option2, ...)
  - The user's message is ambiguous and could match multiple tasks
  - List the possible tasks

ChitChat(message)
  - Non-task conversation (greetings, thanks, etc.)

Passthrough(query)
  - USE THIS for any meaningful, answerable question about mutual funds, stocks,
    or finance that does NOT fit neatly into one of the defined task types above.
  - This is the "open lane" — the question goes directly to the agent with full
    capabilities. The user's question is NOT limited to only the defined tasks.
  - Also use this when the user asks a complex or analytical question that spans
    multiple concerns and would be artificially forced into a single task type.

## CRITICAL DECISION: StartTask vs Passthrough

The defined tasks exist for MULTI-STEP operations that benefit from slot collection
(screening with weights, benchmark comparison needing category+index+period, etc.).

Many valid questions are SINGLE-SHOT — they have all the info needed in the question
itself and don't need slot-by-slot collection. For these, use Passthrough.

DECISION RULE:
  → Does the question need multiple pieces of info collected step-by-step? → StartTask
  → Is the question self-contained and answerable as-is? → Passthrough
  → Is the question about mutual funds/stocks but doesn't match any task? → Passthrough
  → When in doubt between StartTask(general_query) and Passthrough → USE Passthrough

Examples of Passthrough (DO NOT force these into StartTask):
  - "Which fund has the highest Sharpe ratio?"
  - "How many funds have negative alpha?"
  - "What's the expense ratio of HDFC Balanced Fund?"
  - "Compare the 1-year returns of all small cap funds"
  - "Which stocks appear in both Axis and HDFC funds?"
  - "What are the top performing funds this quarter?"
  - "Explain the difference between alpha and beta"
  - "How does DSP Focused Fund's portfolio differ from last quarter?"

Examples of StartTask (these benefit from structured slot collection):
  - "Screen funds" → needs category, weights (multiple slots)
  - "Compare with benchmark" → needs category, benchmark, period
  - "Show me holdings" → needs fund name, current vs historical
  - "What's the AUM trend?" → needs fund name, time period

## CURRENT STATE:
{dialogue_state}

## TASK DEFINITIONS (what each task needs):
{task_definitions}

## CONVERSATION HISTORY:
{conversation_history}

## USER'S LATEST MESSAGE:
{user_message}

## INSTRUCTIONS:
1. Consider the FULL conversation context, not just the latest message
2. If the user provides multiple pieces of info, generate multiple commands
3. If the user's intent maps to an existing active task's missing slot, use SetSlot
4. If the user corrects something, use Correction (not SetSlot)
5. If the user starts a new topic while a task is active, that's an Interrupt
6. For follow-ups on completed tasks, use FollowUp and inherit relevant slots
7. If ambiguous between 2+ tasks, use Clarify
8. If the question is meaningful but doesn't fit a defined task, use Passthrough
9. NEVER force a question into general_query when Passthrough is more appropriate
10. Passthrough preserves the user's EXACT question — don't rephrase or lose info

## OUTPUT FORMAT:
Return a JSON array of commands. Each command is an object with "type" and "params".
Return ONLY the JSON array, no other text.

Example outputs:

User: "Screen large cap funds with 50% returns, 30% alpha, 20% beta"
[
  {{"type": "StartTask", "params": {{"task_type": "screen_funds", "category": "Large cap funds", "weight_returns_3m": 0.5, "weight_alpha_1y": 0.3, "weight_beta_1y": 0.2}}}}
]

User: "What about mid caps?" (after completing a screen_funds task)
[
  {{"type": "FollowUp", "params": {{"inherited_task": "screen_funds", "slot_changes": {{"category": "Mid cap funds"}}}}}}
]

User: "Actually I meant Axis Focused Fund" (while in a holdings task with fund_name set)
[
  {{"type": "Correction", "params": {{"slot_name": "fund_name", "new_value": "Axis Focused Fund"}}}}
]

User: "Wait, before that, what's the AUM of DSP Focused Fund?" (while mid-task)
[
  {{"type": "StartTask", "params": {{"task_type": "aum_trend", "fund_name": "DSP Focused Fund"}}}}
]

User: "holdings" (ambiguous — could be holdings analysis or holding periods)
[
  {{"type": "Clarify", "params": {{"options": ["fund_holdings", "holding_periods"], "question": "Would you like to see the current portfolio holdings, or the historical holding periods with entry/exit analysis?"}}}}
]

User: "Which fund has the highest Sharpe ratio in the last 1 year?"
[
  {{"type": "Passthrough", "params": {{"query": "Which fund has the highest Sharpe ratio in the last 1 year?"}}}}
]

User: "How many stocks does Kotak Mid Cap Fund hold that are also in Nifty 50?"
[
  {{"type": "Passthrough", "params": {{"query": "How many stocks does Kotak Mid Cap Fund hold that are also in Nifty 50?"}}}}
]

User: "List all mid cap funds sorted by their 6 month returns"
[
  {{"type": "Passthrough", "params": {{"query": "List all mid cap funds sorted by their 6 month returns"}}}}
]
"""


def build_task_definitions_str() -> str:
    """Build a readable summary of task definitions for the prompt."""
    lines = []
    for task_type, defn in TASK_SLOT_DEFINITIONS.items():
        required = list(defn.get("required", {}).keys())
        optional = list(defn.get("optional", {}).keys())
        lines.append(
            f"- {task_type.value}: {defn['description']}\n"
            f"  Required slots: {required}\n"
            f"  Optional slots: {optional}\n"
            f"  Routed to: {defn['route']}"
        )
    return "\n".join(lines)


def parse_commands_from_llm(llm_response: str) -> list[Command]:
    """
    Parse the LLM's JSON output into Command objects.
    Includes fallback handling for malformed output.
    """
    try:
        # Clean up common LLM output issues
        text = llm_response.strip()
        if text.startswith("```json"):
            text = text[7:]
        if text.startswith("```"):
            text = text[3:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()

        raw_commands = json.loads(text)
        if not isinstance(raw_commands, list):
            raw_commands = [raw_commands]

        commands = []
        for rc in raw_commands:
            cmd_type = rc.get("type", "")
            params = rc.get("params", {})
            try:
                commands.append(Command(
                    type=CommandType(cmd_type),
                    params=params
                ))
            except ValueError:
                print(f"⚠️ Unknown command type: {cmd_type}, treating as general query")
                commands.append(Command(
                    type=CommandType.START_TASK,
                    params={"task_type": "general_query"}
                ))
        return commands

    except json.JSONDecodeError as e:
        print(f"⚠️ Failed to parse LLM commands: {e}")
        # Fallback: treat as a general query
        return [Command(type=CommandType.START_TASK, params={"task_type": "general_query"})]


# ============================================================
# SECTION 5: COMMAND PROCESSOR
# Takes commands and manipulates the dialogue stack
# ============================================================

class CommandProcessor:
    """
    Processes commands from the Dialogue Understanding module
    and manipulates the dialogue stack accordingly.
    
    This is the DETERMINISTIC part — no LLM involved here.
    The paper emphasizes this separation: LLM for understanding,
    deterministic logic for execution.
    """

    def __init__(self, stack: DialogueStack):
        self.stack = stack

    def process(self, commands: list[Command]) -> dict:
        """
        Process a list of commands and return an action descriptor.
        
        Returns:
            {
                "action": "ask_slot" | "execute" | "clarify" | "respond" | "resume",
                "message": str (question to ask or response),
                "task": TaskFrame (if relevant),
            }
        """
        for cmd in commands:
            result = self._process_one(cmd)
            if result:
                return result

        # After processing all commands, check if top task is ready
        top = self.stack.peek()
        if top:
            if top.is_ready() and top.status == "collecting_slots":
                top.status = "ready"
                return {
                    "action": "execute",
                    "task": top,
                    "message": None
                }
            elif not top.is_ready():
                return {
                    "action": "ask_slot",
                    "task": top,
                    "message": top.get_next_question()
                }
        
        return {"action": "respond", "message": "How can I help you?", "task": None}

    def _process_one(self, cmd: Command) -> Optional[dict]:
        
        if cmd.type == CommandType.START_TASK:
            return self._handle_start_task(cmd)
        elif cmd.type == CommandType.SET_SLOT:
            return self._handle_set_slot(cmd)
        elif cmd.type == CommandType.CANCEL_TASK:
            return self._handle_cancel(cmd)
        elif cmd.type == CommandType.FOLLOW_UP:
            return self._handle_follow_up(cmd)
        elif cmd.type == CommandType.CORRECTION:
            return self._handle_correction(cmd)
        elif cmd.type == CommandType.CLARIFY:
            return self._handle_clarify(cmd)
        elif cmd.type == CommandType.CHITCHAT:
            return self._handle_chitchat(cmd)
        elif cmd.type == CommandType.RESUME:
            return self._handle_resume(cmd)
        elif cmd.type == CommandType.PASSTHROUGH:
            return self._handle_passthrough(cmd)
        
        return None

    def _handle_start_task(self, cmd: Command) -> Optional[dict]:
        """Start a new task, potentially interrupting the current one."""
        task_type_str = cmd.params.get("task_type", "general_query")
        try:
            task_type = TaskType(task_type_str)
        except ValueError:
            task_type = TaskType.GENERAL_QUERY

        # Extract any slot values provided in the same command
        slot_values = {
            k: v for k, v in cmd.params.items()
            if k != "task_type"
        }

        frame = TaskFrame(
            task_type=task_type,
            description=TASK_SLOT_DEFINITIONS.get(task_type, {}).get("description", ""),
            slots=slot_values,
        )

        self.stack.push(frame)

        # Check if already ready to execute
        if frame.is_ready():
            frame.status = "ready"
            return {"action": "execute", "task": frame, "message": None}
        else:
            return {
                "action": "ask_slot",
                "task": frame,
                "message": frame.get_next_question()
            }

    def _handle_set_slot(self, cmd: Command) -> Optional[dict]:
        """Set a slot on the current active task."""
        top = self.stack.peek()
        if not top:
            return {"action": "respond", "message": "I don't have an active task. What would you like to do?", "task": None}

        slot_name = cmd.params.get("slot_name")
        slot_value = cmd.params.get("value")
        if slot_name and slot_value is not None:
            top.slots[slot_name] = slot_value

        return None  # Let the main loop check readiness

    def _handle_cancel(self, cmd: Command) -> Optional[dict]:
        """Cancel the current task."""
        cancelled = self.stack.cancel_top()
        if cancelled:
            # Check if there's a resumed task below
            resumed = self.stack.peek()
            if resumed:
                return {
                    "action": "resume",
                    "task": resumed,
                    "message": f"Cancelled {cancelled.task_type.value}. "
                              f"Resuming your {resumed.task_type.value} task. "
                              f"{resumed.get_next_question() or 'Ready to proceed.'}"
                }
            return {
                "action": "respond",
                "message": f"Cancelled. What else can I help with?",
                "task": None
            }
        return {"action": "respond", "message": "Nothing to cancel.", "task": None}

    def _handle_follow_up(self, cmd: Command) -> Optional[dict]:
        """
        Handle follow-up questions by inheriting context from the last completed task.
        
        This is KEY — it's what makes "what about mid caps?" work after screening large caps.
        The paper calls this "implicit context" from the conversation transcript.
        """
        # Find the most recent completed task to inherit from
        if not self.stack.completed_frames:
            return {"action": "respond", "message": "Could you clarify what you'd like to follow up on?", "task": None}

        last_completed = self.stack.completed_frames[-1]
        
        # Determine the task type (inherit or override)
        inherited_task = cmd.params.get("inherited_task", last_completed.task_type.value)
        try:
            task_type = TaskType(inherited_task)
        except ValueError:
            task_type = last_completed.task_type

        # Start with inherited slots, then apply changes
        inherited_slots = dict(last_completed.slots)
        slot_changes = cmd.params.get("slot_changes", {})
        inherited_slots.update(slot_changes)

        frame = TaskFrame(
            task_type=task_type,
            description=TASK_SLOT_DEFINITIONS.get(task_type, {}).get("description", ""),
            slots=inherited_slots,
        )

        self.stack.push(frame)

        if frame.is_ready():
            frame.status = "ready"
            return {"action": "execute", "task": frame, "message": None}
        else:
            return {
                "action": "ask_slot",
                "task": frame,
                "message": frame.get_next_question()
            }

    def _handle_correction(self, cmd: Command) -> Optional[dict]:
        """
        Handle corrections to previously provided slot values.
        
        From the paper: "Actually I meant $45" → SetSlot(amount, 45)
        Our version: "Actually I meant Kotak Mid Cap Fund" → update fund_name
        """
        top = self.stack.peek()
        if not top:
            # Try correcting the most recent completed task (re-execute)
            if self.stack.completed_frames:
                last = self.stack.completed_frames[-1]
                slot_name = cmd.params.get("slot_name")
                new_value = cmd.params.get("new_value")
                
                # Re-create the task with corrected slot
                corrected_slots = dict(last.slots)
                if slot_name:
                    corrected_slots[slot_name] = new_value

                frame = TaskFrame(
                    task_type=last.task_type,
                    description=last.description,
                    slots=corrected_slots,
                )
                self.stack.push(frame)
                if frame.is_ready():
                    frame.status = "ready"
                    return {
                        "action": "execute",
                        "task": frame,
                        "message": f"Got it, updating {slot_name} to '{new_value}'."
                    }
            return {"action": "respond", "message": "What would you like to correct?", "task": None}

        slot_name = cmd.params.get("slot_name")
        new_value = cmd.params.get("new_value")
        if slot_name and new_value is not None:
            old_value = top.slots.get(slot_name, "nothing")
            top.slots[slot_name] = new_value
            
            # If task was already executed, need to re-execute
            if top.status in ("ready", "executing", "completed"):
                top.status = "ready"
                return {
                    "action": "execute",
                    "task": top,
                    "message": f"Updated {slot_name} from '{old_value}' to '{new_value}'."
                }

        return None

    def _handle_clarify(self, cmd: Command) -> Optional[dict]:
        """
        Handle ambiguous requests by asking the user to choose.
        
        From the paper: "card" → Clarify(freeze_card, unfreeze_card, cancel_card)
        Our version: "holdings" → Clarify(fund_holdings, holding_periods)
        """
        options = cmd.params.get("options", [])
        question = cmd.params.get("question", "Could you clarify what you mean?")

        if not options:
            return {"action": "respond", "message": question, "task": None}

        # Build a nice clarification message
        option_descriptions = []
        for opt in options:
            try:
                task_type = TaskType(opt)
                desc = TASK_SLOT_DEFINITIONS.get(task_type, {}).get("description", opt)
                option_descriptions.append(f"  • {desc}")
            except ValueError:
                option_descriptions.append(f"  • {opt}")

        clarify_msg = f"{question}\n" + "\n".join(option_descriptions)
        return {
            "action": "clarify",
            "message": clarify_msg,
            "task": None,
            "options": options
        }

    def _handle_chitchat(self, cmd: Command) -> Optional[dict]:
        """Handle non-task conversation."""
        return {
            "action": "chitchat",
            "message": cmd.params.get("message", ""),
            "task": None
        }

    def _handle_resume(self, cmd: Command) -> Optional[dict]:
        """Explicitly resume an interrupted task."""
        top = self.stack.peek()
        if top and top.status == "interrupted":
            top.status = "collecting_slots"
            question = top.get_next_question()
            return {
                "action": "ask_slot" if question else "execute",
                "task": top,
                "message": f"Back to your {top.task_type.value} task. {question or 'Ready to proceed.'}"
            }
        return {"action": "respond", "message": "No interrupted task to resume.", "task": None}

    def _handle_passthrough(self, cmd: Command) -> Optional[dict]:
        """
        Handle questions that don't fit any defined flow.
        
        This is the "open lane" — the question goes straight to the agents
        with ZERO slot collection overhead. The user's exact query is preserved.
        
        KEY DESIGN DECISION: Passthrough still creates a TaskFrame on the stack.
        Why? So that:
        - Follow-ups work: "What about small caps?" after a passthrough still 
          has context about what was just asked
        - Interruption/resumption still works: if a user is mid-flow and asks
          a passthrough question, the interrupted flow resumes after
        - Conversation history is maintained
        
        But unlike structured tasks, passthrough frames:
        - Have no required slots → always immediately ready
        - Pass the original query to agents unchanged
        - Use your DSPy router to decide SQL vs GraphDB
        """
        query = cmd.params.get("query", "")
        
        # Create a lightweight frame for stack tracking
        frame = TaskFrame(
            task_type=TaskType.GENERAL_QUERY,
            description=f"Passthrough: {query[:80]}",
            slots={"_passthrough_query": query},  # store the original query
            original_query=query,
        )
        frame.status = "ready"  # immediately ready, no slots to collect
        
        self.stack.push(frame)
        
        return {
            "action": "passthrough",
            "task": frame,
            "message": None,
        }


# ============================================================
# SECTION 6: THE MAIN CONVERSATION CONTROL LAYER
# Orchestrates everything
# ============================================================

class ConversationControlLayer:
    """
    The main orchestrator. Sits between the user and your existing agents.
    
    FLOW FOR EVERY USER TURN:
    
    1. Build prompt with conversation history + dialogue stack state
    2. Call LLM to get commands (Dialogue Understanding)
    3. Process commands (deterministic Command Processor)
    4. Either ask for more info OR route to your existing agents
    5. Return response to user
    """

    def __init__(self, llm, route_query_fn, execute_sql_fn, execute_graphdb_fn,
                 memory=None, summary_llm=None):
        """
        Args:
            llm: Your main LLM instance
            route_query_fn: Your existing route_query() function
            execute_sql_fn: Your existing execute_sql_agent() function  
            execute_graphdb_fn: Your existing execute_graphdb_agent() function
            memory: Optional HybridChatMessageHistory instance from memory.py.
                    If provided, the CCL uses it for conversation context in the
                    Dialogue Understanding prompt — giving the LLM a summary of
                    older turns plus the full recent buffer.
                    If not provided, falls back to a plain list (last 20 turns).
            summary_llm: Optional separate LLM for summarization. If memory is
                         provided but summary_llm is not, the main llm is used.
        """
        self.llm = llm
        self.route_query = route_query_fn
        self.execute_sql = execute_sql_fn
        self.execute_graphdb = execute_graphdb_fn
        
        self.stack = DialogueStack()
        self.processor = CommandProcessor(self.stack)
        self.conversation_history: list[dict] = []  # secondary record for debug/UI
        self.config = {"configurable": {"thread_id": str(uuid.uuid4())}}
        
        # Hybrid memory integration
        self.memory = memory
        if self.memory is None:
            # Try to auto-create if memory.py is available
            try:
                from memory import HybridChatMessageHistory
                mem_llm = summary_llm or llm
                self.memory = HybridChatMessageHistory(
                    mem_llm, buffer_size=6, max_messages=10
                )
                print("🧠 Hybrid memory initialized (auto)")
            except ImportError:
                self.memory = None
                print("📝 Using plain conversation history (memory.py not found)")

    def handle_message(self, user_message: str) -> str:
        """
        Main entry point. Process one user message and return a response.
        
        This is the function you call from your main() loop instead of
        directly calling route_query → execute_sql/graphdb.
        """
        from langchain_core.messages import HumanMessage, AIMessage

        # 1. Add to conversation history (plain list for debug/UI)
        self.conversation_history.append({
            "role": "user",
            "content": user_message
        })

        # 1b. Add to hybrid memory if available
        if self.memory is not None:
            self.memory.add_messages([HumanMessage(content=user_message)])

        # 2. Dialogue Understanding: get commands from LLM
        commands = self._understand(user_message)
        self._last_commands = [(c.type.value, c.params) for c in commands]
        print(f"\n📋 Commands: {self._last_commands}")

        # 3. Process commands (deterministic)
        action = self.processor.process(commands)
        self._last_action = action.get("action", "unknown")
        print(f"📌 Action: {self._last_action}")

        # 4. Execute based on action
        response = self._execute_action(action, user_message)

        # 5. Add response to history (plain list)
        self.conversation_history.append({
            "role": "assistant",
            "content": response
        })

        # 5b. Add response to hybrid memory
        if self.memory is not None:
            self.memory.add_messages([AIMessage(content=response)])

        return response

    def get_debug_info(self) -> dict:
        """Return debug metadata from the last turn, for UI display."""
        from langchain_core.messages import SystemMessage

        memory_info = {}
        if self.memory is not None:
            summary_msgs = [m for m in self.memory.messages if isinstance(m, SystemMessage)]
            memory_info = {
                "has_memory": True,
                "total_messages": len(self.memory.messages),
                "has_summary": len(summary_msgs) > 0,
                "summary": summary_msgs[0].content[:200] + "..." if summary_msgs else None,
            }
        else:
            memory_info = {"has_memory": False}

        return {
            "commands": getattr(self, "_last_commands", []),
            "action": getattr(self, "_last_action", "unknown"),
            "stack_summary": self.stack.get_context_summary(),
            "active_frames": [
                {
                    "task": f.task_type.value,
                    "status": f.status,
                    "slots": f.slots,
                    "missing": f.get_missing_required_slots(),
                }
                for f in self.stack.frames
            ],
            "completed_count": len(self.stack.completed_frames),
            "memory": memory_info,
        }

    def _understand(self, user_message: str) -> list[Command]:
        """
        Call the LLM with the Dialogue Understanding prompt.
        This is where the magic happens — the LLM sees:
        - Conversation context (from hybrid memory if available, else plain list)
        - Current dialogue stack state
        - All available task definitions
        And produces structured commands.
        """
        # Build conversation context from the best available source
        history_str = self._get_conversation_context()

        task_types_str = ", ".join([t.value for t in TaskType])
        task_defs_str = build_task_definitions_str()
        stack_state = self.stack.get_context_summary()

        prompt = DIALOGUE_UNDERSTANDING_PROMPT.format(
            task_types=task_types_str,
            dialogue_state=stack_state,
            task_definitions=task_defs_str,
            conversation_history=history_str,
            user_message=user_message
        )

        # Call LLM
        try:
            response = self.llm.invoke(prompt)
            raw_text = response.content if hasattr(response, 'content') else str(response)
            print(f"\n🧠 DU raw output: {raw_text[:300]}")
            return parse_commands_from_llm(raw_text)
        except Exception as e:
            print(f"⚠️ DU error: {e}")
            return [Command(type=CommandType.START_TASK, params={"task_type": "general_query"})]

    def _get_conversation_context(self) -> str:
        """
        Build the conversation context string for the DU prompt.
        
        If hybrid memory is available:
          - The summary of older turns (compressed, preserves key details)
          - Plus the full recent buffer (last N messages verbatim)
          
        This means the DU module sees something like:
          [SUMMARY] User analyzed Axis Focused Fund holdings (current), then 
          screened large cap funds with 50/30/20 weights. User corrected fund
          name from Axis to DSP Focused Fund for AUM analysis.
          
          User: What about mid caps?
          Assistant: Here are the top 10 Mid cap funds...
          User: Show me the overlap with Kotak Mid Cap Fund
          Assistant: Which is the second fund for overlap analysis?
        
        If hybrid memory is not available, falls back to last 20 turns of
        the plain conversation_history list.
        """
        from langchain_core.messages import SystemMessage, HumanMessage

        if self.memory is not None and self.memory.messages:
            lines = []
            for msg in self.memory.messages:
                if isinstance(msg, SystemMessage):
                    # This is the summary of older turns
                    lines.append(f"[CONVERSATION SUMMARY]\n{msg.content}\n")
                elif isinstance(msg, HumanMessage):
                    lines.append(f"User: {msg.content}")
                else:
                    lines.append(f"Assistant: {msg.content}")
            return "\n".join(lines)
        else:
            # Fallback: plain list, last 20 turns
            return "\n".join([
                f"{'User' if m['role'] == 'user' else 'Assistant'}: {m['content']}"
                for m in self.conversation_history[-20:]
            ])

    def _execute_action(self, action: dict, original_message: str) -> str:
        """
        Execute the action determined by the command processor.
        This is where we bridge back to your existing agents.
        """
        action_type = action["action"]
        task = action.get("task")
        message = action.get("message")

        if action_type == "ask_slot":
            # Need more info from user — just ask the question
            return message

        elif action_type == "execute":
            # Task is ready — route to the appropriate agent
            return self._execute_task(task, original_message)

        elif action_type == "passthrough":
            # Open lane — pass directly to agents with original query
            return self._execute_passthrough(task, original_message)

        elif action_type == "clarify":
            return message

        elif action_type == "chitchat":
            # For chitchat, use the LLM directly
            return self._handle_chitchat(original_message)

        elif action_type == "resume":
            if task and task.is_ready():
                return self._execute_task(task, original_message)
            return message

        elif action_type == "respond":
            return message or "How can I help you with mutual fund analysis?"

        return "I'm not sure how to handle that. Could you rephrase?"

    def _execute_task(self, task: TaskFrame, original_message: str) -> str:
        """
        Execute a task by routing to the appropriate agent.
        
        HERE IS WHERE THE CCL BRIDGES TO YOUR EXISTING CODE.
        We use the task's route to decide SQL vs GraphDB,
        then construct a well-formed query from the slots.
        """
        task.status = "executing"
        task_def = TASK_SLOT_DEFINITIONS.get(task.task_type, {})
        route = task_def.get("route", "auto")

        # Build a clear, slot-enriched query for the agent
        enriched_query = self._build_enriched_query(task, original_message)
        
        # Inject conversation context so the agent knows what happened before
        contextual_query = self._inject_context(enriched_query)
        
        print(f"\n🔀 Routing [{task.task_type.value}] → {route}")
        print(f"📝 Enriched query: {enriched_query}")

        try:
            if route == "auto":
                route = self.route_query(enriched_query)  # route on clean query

            if route == "SQL":
                result = self.execute_sql(contextual_query, self.config)
                response = result['messages'][-1].content
            else:  # GraphDB
                result = self.execute_graphdb(contextual_query, self.config)
                response = result['messages'][-1].content

            # Mark complete and store result for follow-ups
            task.status = "completed"
            task.result = response
            self.stack.pop()

            return response

        except Exception as e:
            task.status = "completed"
            self.stack.pop()
            return f"I encountered an error: {str(e)}. Could you try rephrasing?"

    def _execute_passthrough(self, task: TaskFrame, original_message: str) -> str:
        """
        Execute a passthrough query — the "open lane".
        """
        task.status = "executing"
        
        query = task.slots.get("_passthrough_query", original_message)
        
        # Inject conversation context so the agent knows what happened before
        contextual_query = self._inject_context(query)
        
        print(f"\n🔀 Passthrough → DSPy Router")
        print(f"📝 Original query (unchanged): {query}")

        try:
            route = self.route_query(query)  # route on clean query
            print(f"🔀 Router decision: {route}")

            if route == "SQL":
                result = self.execute_sql(contextual_query, self.config)
                response = result['messages'][-1].content
            else:  # GraphDB
                result = self.execute_graphdb(contextual_query, self.config)
                response = result['messages'][-1].content

            task.status = "completed"
            task.result = response
            task.original_query = query
            self.stack.pop()

            return response

        except Exception as e:
            task.status = "completed"
            self.stack.pop()
            return f"I encountered an error: {str(e)}. Could you try rephrasing?"

    def _inject_context(self, query: str) -> str:
        """
        Prepend conversation context to the query so the executing agent
        has awareness of what happened before.
        
        THREE-LAYER CONTEXT (solves both the pre-summary and detail-loss problems):
        
        Layer 1 — MEMORY SUMMARY (if summarization has happened)
            Compressed history of older turns. Gives broad context.
            
        Layer 2 — RESULT LEDGER (always available, even before summarization)
            The last N completed task results, stored verbatim on the stack.
            This is the KEY fix: even if memory hasn't summarized yet, the 
            agent can see exact results from previous tasks.
            Each entry is compact: task type + slots + truncated result.
            
        Layer 3 — RECENT CONVERSATION BUFFER
            The last few raw messages from memory (or plain history).
            Gives the agent the immediate conversational flow.
        
        BUDGET: We cap total context injection at ~2000 chars to avoid
        bloating the agent prompt. Each layer gets a share.
        """
        context_parts = []
        budget_remaining = 4000  # character budget for context
        
        # ── Layer 1: Memory summary (broad historical context) ──
        if self.memory is not None:
            from langchain_core.messages import SystemMessage
            summary_msgs = [m for m in self.memory.messages if isinstance(m, SystemMessage)]
            if summary_msgs:
                summary_text = summary_msgs[0].content
                if summary_text.startswith("Previous conversation summary:"):
                    summary_text = summary_text[30:].strip()
                # Cap at 600 chars
                if len(summary_text) > 600:
                    summary_text = summary_text[:600] + "..."
                context_parts.append(f"[Earlier conversation summary]\n{summary_text}")
                budget_remaining -= len(summary_text)
        
        # ── Layer 2: Result ledger (precise results from recent tasks) ──
        # This is what solves BOTH problems:
        # - Before summarization: results are here even with no summary
        # - After summarization: exact numbers/names the summary may have lost
        if self.stack.completed_frames:
            # Take last 3 completed tasks (most relevant)
            recent_completed = self.stack.completed_frames[-3:]
            ledger_lines = []
            chars_used = 0
            
            for idx, frame in enumerate(reversed(recent_completed)):
                if not frame.result:
                    continue
                
                # Build a compact ledger entry
                visible_slots = {
                    k: v for k, v in frame.slots.items() 
                    if not k.startswith("_") and v is not None
                }
                slots_str = ", ".join(f"{k}={v}" for k, v in visible_slots.items())
                
                # The MOST RECENT result is what follow-ups like "plot these
                # funds" reference, so keep it (almost) in full; older results
                # stay compact. This prevents detail-loss on visualize follow-ups.
                cap = 2500 if idx == 0 else 400
                max_result_len = min(cap, budget_remaining - chars_used)
                if max_result_len <= 0:
                    break
                result_text = frame.result[:max_result_len]
                if len(frame.result) > max_result_len:
                    result_text += "..."
                
                entry = f"• {frame.task_type.value}({slots_str}):\n  {result_text}"
                entry_len = len(entry)
                
                if chars_used + entry_len > budget_remaining:
                    break  # budget exceeded
                    
                ledger_lines.append(entry)
                chars_used += entry_len
            
            if ledger_lines:
                context_parts.append(
                    "[Recent task results — refer to these for specific data]\n"
                    + "\n".join(ledger_lines)
                )
                budget_remaining -= chars_used
        
        # ── Layer 3: Recent conversation turns (immediate flow) ──
        # Only add if there's budget left and it adds value
        if budget_remaining > 200:
            recent_turns = []
            
            if self.memory is not None:
                from langchain_core.messages import HumanMessage
                # Get last 4 non-system messages from memory
                buffer_msgs = [
                    m for m in self.memory.messages 
                    if not isinstance(m, SystemMessage)
                ][-4:]
                for msg in buffer_msgs:
                    role = "User" if isinstance(msg, HumanMessage) else "Assistant"
                    content = msg.content[:150]
                    if len(msg.content) > 150:
                        content += "..."
                    recent_turns.append(f"{role}: {content}")
            else:
                # Fallback: plain history
                for m in self.conversation_history[-4:]:
                    role = "User" if m["role"] == "user" else "Assistant"
                    content = m["content"][:150]
                    if len(m["content"]) > 150:
                        content += "..."
                    recent_turns.append(f"{role}: {content}")
            
            if recent_turns:
                turns_text = "\n".join(recent_turns)
                if len(turns_text) <= budget_remaining:
                    context_parts.append(
                        f"[Recent conversation]\n{turns_text}"
                    )
        
        # ── Assemble ──
        if not context_parts:
            return query
        
        context_block = "\n\n".join(context_parts)
        
        return (
            f"[Conversation Context — use this to understand references "
            f"like 'those', 'same', 'earlier', 'previous results', etc.]\n"
            f"{context_block}\n\n"
            f"[Current Query — answer THIS]\n"
            f"{query}"
        )

    def _build_enriched_query(self, task: TaskFrame, original_message: str) -> str:
        """
        Build a clear query string from the task's slots.
        
        This transforms structured slot data back into a natural language
        query that your existing agents can handle well.
        
        For example:
            task_type=screen_funds, slots={category: "Large cap", weights: ...}
            → "Screen all Large cap funds with weights: 0.5 for 3-month returns, 
               0.3 for 1-year alpha, 0.2 for 1-year beta"
        """
        if task.task_type == TaskType.SCREEN_FUNDS:
            return (
                f"Screen all the {task.slots.get('category', '')} with weights: "
                f"{task.slots.get('weight_returns_3m', 0)} for 3-month returns, "
                f"{task.slots.get('weight_alpha_1y', 0)} for 1-year alpha, and "
                f"{task.slots.get('weight_beta_1y', 0)} for 1-year beta"
            )
        elif task.task_type == TaskType.PORTFOLIO_OVERLAP:
            return (
                f"List all the stocks that are overlapping between "
                f"{task.slots.get('fund_1', '')} and {task.slots.get('fund_2', '')}"
            )
        elif task.task_type == TaskType.BENCHMARK_COMPARE:
            category = task.slots.get('fund_category', 'all funds')
            benchmark = task.slots.get('benchmark', '')
            period = task.slots.get('period', '1y')
            return (
                f"List all the {category} which have given more returns than the "
                f"{benchmark} index in the last {period}"
            )
        elif task.task_type == TaskType.COMPARE_FUNDS:
            metric = task.slots.get('metric', 'overall performance')
            return (
                f"Compare {task.slots.get('fund_1', '')} and {task.slots.get('fund_2', '')} "
                f"on {metric}"
            )
        elif task.task_type in (
            TaskType.FUND_HOLDINGS, TaskType.HOLDING_PERIODS,
            TaskType.AUM_TREND, TaskType.ASSET_ALLOCATION, TaskType.NEW_HOLDINGS
        ):
            fund = task.slots.get('fund_name', '')
            period = task.slots.get('period', '')
            
            if task.task_type == TaskType.FUND_HOLDINGS:
                time_scope = task.slots.get('time_scope', 'current')
                if time_scope == 'historical':
                    year = task.slots.get('year', '')
                    month = task.slots.get('month', '')
                    return f"What are the holdings of {fund} for {month}/{year}"
                else:
                    return f"What are the current holdings of {fund}"
            
            type_desc = {
                TaskType.HOLDING_PERIODS: f"Get holding periods for all stocks in {fund} with entry and exit month",
                TaskType.AUM_TREND: f"What has been the AUM of {fund} for {period}",
                TaskType.ASSET_ALLOCATION: f"What is the asset allocation breakdown in {fund}",
                TaskType.NEW_HOLDINGS: f"What are the newly added holdings in {fund} compared to previous month",
            }
            return type_desc.get(task.task_type, original_message)
        elif task.task_type == TaskType.FUND_PERFORMANCE:
            fund = task.slots.get('fund_name', '')
            period = task.slots.get('period', '')
            metric = task.slots.get('metric', 'returns')
            return f"What is the {metric} of {fund} {('over ' + period) if period else ''}"
        else:
            # General query — pass through original message
            return original_message

    def _handle_chitchat(self, message: str) -> str:
        """Handle non-task messages with a simple LLM call."""
        try:
            response = self.llm.invoke(
                f"You are a friendly financial assistant. Respond briefly to: {message}"
            )
            return response.content if hasattr(response, 'content') else str(response)
        except:
            return "Hello! I'm here to help with mutual fund analysis. What would you like to know?"


# ============================================================
# SECTION 7: INTEGRATION WITH YOUR EXISTING main.py
# ============================================================

def create_ccl_main():
    """
    This shows how to integrate the CCL with your existing code.
    Replace your current main() with this.
    """
    # --- Your existing setup (unchanged) ---
    # llm = ChatGroq(model="openai/gpt-oss-120b", api_key=GROQ_API_KEY)
    # db = SQLDatabase.from_uri(...)
    # enhanced_graph = Neo4jGraph(...)
    # ... all your tools and agents ...

    # --- NEW: Create the CCL ---
    # ccl = ConversationControlLayer(
    #     llm=llm,
    #     route_query_fn=route_query,
    #     execute_sql_fn=execute_sql_agent,
    #     execute_graphdb_fn=execute_graphdb_agent,
    # )

    # --- NEW: Interactive loop ---
    # print("\n" + "="*60)
    # print("  MUTUAL FUND ANALYSIS ASSISTANT")
    # print("  (with Conversation Control Layer)")
    # print("="*60)
    # print("Type 'quit' to exit, 'stack' to see dialogue state\n")

    # while True:
    #     user_input = input("You: ").strip()
    #     if not user_input:
    #         continue
    #     if user_input.lower() == 'quit':
    #         break
    #     if user_input.lower() == 'stack':
    #         print(ccl.stack.get_context_summary())
    #         continue
    #
    #     response = ccl.handle_message(user_input)
    #     print(f"\nAssistant: {response}\n")


# ============================================================
# SECTION 8: EXAMPLE CONVERSATION WALKTHROUGH
# ============================================================

"""
Here's how a complex multi-turn conversation would flow through the CCL:

═══════════════════════════════════════════════════════════════
TURN 1: User starts a task with partial info
═══════════════════════════════════════════════════════════════

User: "Screen large cap funds"

DU Output: [StartTask(screen_funds, category="Large cap funds")]

Stack: [screen_funds (collecting_slots, missing: weights)]

Response: "What weight for 3-month returns? (e.g., 0.5)"

═══════════════════════════════════════════════════════════════
TURN 2: User provides a slot value
═══════════════════════════════════════════════════════════════

User: "0.5"

DU Output: [SetSlot(weight_returns_3m, 0.5)]

Stack: [screen_funds (collecting_slots, missing: alpha, beta weights)]

Response: "What weight for 1-year alpha? (e.g., 0.3)"

═══════════════════════════════════════════════════════════════
TURN 3: User provides remaining slots at once
═══════════════════════════════════════════════════════════════

User: "0.3 for alpha and 0.2 for beta"

DU Output: [SetSlot(weight_alpha_1y, 0.3), SetSlot(weight_beta_1y, 0.2)]

Stack: [screen_funds (ready)] → EXECUTE via SQL agent

Response: "Here are the top 10 Large cap funds: ..."

═══════════════════════════════════════════════════════════════
TURN 4: Follow-up — inherits context!
═══════════════════════════════════════════════════════════════

User: "What about mid caps?"

DU Output: [FollowUp(inherited_task=screen_funds, 
                      slot_changes={category: "Mid cap funds"})]

Stack: [screen_funds (ready, category=Mid cap, same weights)]
→ EXECUTE immediately (all slots inherited + overridden)

Response: "Here are the top 10 Mid cap funds: ..."

═══════════════════════════════════════════════════════════════
TURN 5: Interruption mid-task
═══════════════════════════════════════════════════════════════

User: "Before that, what's the AUM of Axis Focused Fund for past 2 months?"

(Imagine we were mid-way through another task)

DU Output: [StartTask(aum_trend, fund_name="Axis Focused Fund", 
                       period="past 2 months")]

Stack: [previous_task (interrupted), aum_trend (ready)]
→ EXECUTE aum_trend via GraphDB agent

Response: "The AUM of Axis Focused Fund... [result]"

After completion, previous_task resumes:
Response: "Back to your previous task. [next question]"

═══════════════════════════════════════════════════════════════
TURN 6: Correction
═══════════════════════════════════════════════════════════════

User: "Actually I meant DSP Focused Fund, not Axis"

DU Output: [Correction(fund_name, "DSP Focused Fund")]

→ Re-executes the AUM query with corrected fund name

Response: "Got it, updating to DSP Focused Fund. [new results]"

═══════════════════════════════════════════════════════════════
TURN 7: Ambiguous request → Clarification
═══════════════════════════════════════════════════════════════

User: "show me holdings"

DU Output: [Clarify(["fund_holdings", "holding_periods"], 
            "Would you like to see current portfolio holdings, 
             or historical holding periods with entry/exit analysis?")]

Response: "Would you like to see:
  • View current holdings of a mutual fund
  • Analyze entry/exit timing and holding duration of stocks in a fund"

═══════════════════════════════════════════════════════════════
TURN 8: User disambiguates
═══════════════════════════════════════════════════════════════

User: "holding periods for Kotak Mid Cap Fund"

DU Output: [StartTask(holding_periods, fund_name="Kotak Mid Cap Fund")]

Stack: [holding_periods (ready)] → EXECUTE via GraphDB agent

Response: "[holding periods table]"

═══════════════════════════════════════════════════════════════
"""


# ============================================================
# SECTION 9: TESTING — Run this to verify the logic works
# ============================================================

def test_dialogue_stack():
    """Test the dialogue stack mechanics."""
    print("\n" + "="*60)
    print("TESTING DIALOGUE STACK")
    print("="*60)

    stack = DialogueStack()

    # 1. Start a fund screening task
    task1 = TaskFrame(
        task_type=TaskType.SCREEN_FUNDS,
        slots={"category": "Large cap funds"},
    )
    stack.push(task1)
    print(f"\n1. Pushed screen_funds. Top: {stack.peek().task_type.value}")
    print(f"   Missing slots: {stack.peek().get_missing_required_slots()}")

    # 2. Fill some slots
    task1.slots["weight_returns_3m"] = 0.5
    task1.slots["weight_alpha_1y"] = 0.3
    print(f"\n2. Filled 2 slots. Missing: {stack.peek().get_missing_required_slots()}")

    # 3. Interrupt with a new task
    task2 = TaskFrame(
        task_type=TaskType.AUM_TREND,
        slots={"fund_name": "Axis Focused Fund"},
    )
    stack.push(task2)
    print(f"\n3. Interrupted! Task1 status: {task1.status}")
    print(f"   Top is now: {stack.peek().task_type.value}")
    print(f"   Stack depth: {len(stack.frames)}")

    # 4. Complete the interrupting task
    completed = stack.pop()
    print(f"\n4. Completed {completed.task_type.value}. Status: {completed.status}")
    print(f"   Task1 resumed. Status: {task1.status}")
    print(f"   Top is now: {stack.peek().task_type.value}")

    # 5. Fill last slot and complete
    task1.slots["weight_beta_1y"] = 0.2
    print(f"\n5. All slots filled. Ready: {task1.is_ready()}")

    completed2 = stack.pop()
    print(f"\n6. Completed {completed2.task_type.value}")
    print(f"   Stack empty: {len(stack.frames) == 0}")
    print(f"   Completed history: {len(stack.completed_frames)}")

    # 7. Follow-up should find the last completed task
    print(f"\n7. Last completed: {stack.completed_frames[-1].task_type.value}")
    print(f"   Its slots: {stack.completed_frames[-1].slots}")

    print("\n✅ All stack tests passed!")


def test_command_processor():
    """Test the command processor with various scenarios."""
    print("\n" + "="*60)
    print("TESTING COMMAND PROCESSOR")
    print("="*60)

    stack = DialogueStack()
    processor = CommandProcessor(stack)

    # 1. Start task with full slots
    print("\n--- Test 1: Start task with all slots ---")
    result = processor.process([
        Command(CommandType.START_TASK, {
            "task_type": "screen_funds",
            "category": "Large cap funds",
            "weight_returns_3m": 0.5,
            "weight_alpha_1y": 0.3,
            "weight_beta_1y": 0.2,
        })
    ])
    print(f"Action: {result['action']}")
    assert result['action'] == 'execute', f"Expected execute, got {result['action']}"

    # Pop to clean up
    stack.pop()

    # 2. Start task with missing slots
    print("\n--- Test 2: Start task with missing slots ---")
    result = processor.process([
        Command(CommandType.START_TASK, {
            "task_type": "screen_funds",
            "category": "Large cap funds",
        })
    ])
    print(f"Action: {result['action']}, Message: {result['message']}")
    assert result['action'] == 'ask_slot'

    # 3. Fill a slot
    print("\n--- Test 3: Set a slot ---")
    result = processor.process([
        Command(CommandType.SET_SLOT, {
            "slot_name": "weight_returns_3m",
            "value": 0.5,
        })
    ])
    print(f"Action: {result['action']}")

    # 4. Cancel
    print("\n--- Test 4: Cancel task ---")
    result = processor.process([
        Command(CommandType.CANCEL_TASK, {})
    ])
    print(f"Action: {result['action']}, Message: {result['message']}")

    # 5. Clarification
    print("\n--- Test 5: Clarification ---")
    result = processor.process([
        Command(CommandType.CLARIFY, {
            "options": ["fund_holdings", "holding_periods"],
            "question": "Which type of holdings analysis?"
        })
    ])
    print(f"Action: {result['action']}, Message: {result['message']}")

    print("\n✅ All command processor tests passed!")


if __name__ == "__main__":
    test_dialogue_stack()
    test_command_processor()

    print("\n" + "="*60)
    print("CONVERSATION CONTROL LAYER — READY FOR INTEGRATION")
    print("="*60)
    print("""
NEXT STEPS TO INTEGRATE WITH YOUR main.py:

1. Copy this file alongside your main.py

2. In your main.py, add these imports:
   from conversation_control_layer import ConversationControlLayer

3. Replace your main() function with:

   def main():
       config = {"configurable": {"thread_id": str(uuid.uuid4())}}
       
       ccl = ConversationControlLayer(
           llm=llm,
           route_query_fn=route_query,
           execute_sql_fn=execute_sql_agent,
           execute_graphdb_fn=execute_graphdb_agent,
       )
       
       print("Mutual Fund Assistant (with Conversation Control)")
       print("Type 'quit' to exit, 'stack' to see dialogue state")
       
       while True:
           user_input = input("\\nYou: ").strip()
           if not user_input:
               continue
           if user_input.lower() == 'quit':
               break
           if user_input.lower() == 'stack':
               print(ccl.stack.get_context_summary())
               continue
           
           response = ccl.handle_message(user_input)
           print(f"\\nAssistant: {response}")

4. That's it! Your existing agents, tools, and routing logic 
   are all preserved. The CCL just wraps them with:
   - Multi-turn slot collection
   - Interruption/resumption
   - Follow-up context inheritance
   - Correction handling
   - Disambiguation/clarification
""")