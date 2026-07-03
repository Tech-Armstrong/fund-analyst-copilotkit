import os
from dotenv import load_dotenv
load_dotenv()

from langchain_openai import AzureChatOpenAI
from pydantic import BaseModel, Field, model_validator, SecretStr
from langchain_community.utilities import SQLDatabase
from pyprojroot import here
from langchain.tools import tool
from langchain_community.agent_toolkits import SQLDatabaseToolkit
from langchain.agents import create_agent
import yfinance as yf
from typing import Literal
from langgraph.checkpoint.memory import InMemorySaver
from langchain.agents.middleware import HumanInTheLoopMiddleware,TodoListMiddleware
from langgraph.types import Command
import uuid
import dspy

# GraphDB imports
from langchain_neo4j import GraphCypherQAChain, Neo4jGraph
from langchain_core.prompts import PromptTemplate
from langchain_core.output_parsers import StrOutputParser

from conversation_control_layer import ConversationControlLayer
# ============================================
# CONFIGURATION
# ============================================

# Master LLM — Azure OpenAI (gpt-4o)
AZURE_API_KEY          = os.getenv("AZURE_API_KEY", "")
AZURE_API_BASE         = os.getenv("AZURE_API_BASE", "")
AZURE_API_VERSION      = os.getenv("AZURE_API_VERSION", "")
AZURE_DEPLOYMENT_NAME  = os.getenv("AZURE_DEPLOYMENT_NAME", "")

# GraphDB LLM — Azure AI Foundry (gpt-oss-120b)
GRAPHDB_AZURE_API_KEY         = os.getenv("GRAPHDB_AZURE_API_KEY", "")
GRAPHDB_AZURE_API_BASE        = os.getenv("GRAPHDB_AZURE_API_BASE", "")
GRAPHDB_AZURE_API_VERSION     = os.getenv("GRAPHDB_AZURE_API_VERSION", "")
GRAPHDB_AZURE_DEPLOYMENT_NAME = os.getenv("GRAPHDB_AZURE_DEPLOYMENT_NAME", "")

# Neo4j
NEO4J_URL      = os.getenv("NEO4J_URL", "")
NEO4J_USERNAME = os.getenv("NEO4J_USERNAME", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "")


# ============================================
# DATABASE CONNECTIONS
# ============================================

# 1. SQL Database Connection
# Defaults to the bundled SQLite DB next to this file; override with SQLITE_DB_PATH.
sqldb_directory = os.getenv(
    "SQLITE_DB_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "whitelist_db_F.db"),
)
db = SQLDatabase.from_uri(f"sqlite:///{sqldb_directory}")

# 2. Neo4j GraphDB Connection
# Non-fatal: if Neo4j is unreachable (e.g. a paused/deleted Aura instance),
# keep the app booting so SQL/SQLite features still work. GraphDB-routed
# queries will then surface a clear "unavailable" message instead of crashing.
try:
    enhanced_graph = Neo4jGraph(
        url=NEO4J_URL,
        username=NEO4J_USERNAME,
        password=NEO4J_PASSWORD,
        enhanced_schema=True,
    )
    enhanced_graph.refresh_schema()
    print("\n" + "="*60)
    print("NEO4J GRAPH SCHEMA:")
    print("="*60)
    print(enhanced_graph.schema)
    print("="*60 + "\n")
except Exception as _neo4j_err:
    enhanced_graph = None
    print("\n" + "="*60)
    print("WARNING: Neo4j connection failed — GraphDB features are DISABLED.")
    print(f"Reason: {_neo4j_err}")
    print("SQL / SQLite features will still work. Resume the Neo4j Aura")
    print("instance (or fix NEO4J_URL/credentials) and restart to re-enable.")
    print("="*60 + "\n")


# ============================================
# LLM INITIALIZATION
# ============================================

# Master LLM — drives SQL agent, GraphDB agent orchestration, SQLDatabaseToolkit
llm = AzureChatOpenAI(  # type: ignore[call-arg]
    azure_endpoint=AZURE_API_BASE,
    azure_deployment=AZURE_DEPLOYMENT_NAME,
    api_version=AZURE_API_VERSION,
    api_key=SecretStr(AZURE_API_KEY),
)

# GraphDB LLM — used exclusively inside GraphCypherQAChain for Cypher generation
graphdb_llm = AzureChatOpenAI(  # type: ignore[call-arg]
    azure_endpoint=GRAPHDB_AZURE_API_BASE,
    azure_deployment=GRAPHDB_AZURE_DEPLOYMENT_NAME,
    api_version=GRAPHDB_AZURE_API_VERSION,
    api_key=SecretStr(GRAPHDB_AZURE_API_KEY),
)

# ============================================
# QUERY ROUTER
# ============================================

class RoutingDecision(BaseModel):
    route: Literal["SQL", "GraphDB"] = Field(
        description="Chosen execution engine"
    )


class QueryRouter(dspy.Signature):
    """
    Decide whether a user question should be answered using SQL,
    GraphDB, or the Holdings analyzer.

    SQL:
    - Mutual fund screening, ranking
    - Returns, alpha, beta, sharpe ratio comparisons
    - Benchmark comparison
    - Performance metrics and fund scores

    GraphDB:
    - Current/latest fund portfolio holdings
    - Which stocks a fund holds right now
    - Fund → Stock relationships and overlaps
    - Asset allocation, market cap breakdown
    - Newly added or removed holdings vs previous month
    - Short-term or single-snapshot portfolio queries
    - AUM related Questions

    """

    question: str = dspy.InputField(desc="User question")
    reasoning: str = dspy.OutputField(desc="Step-by-step reasoning")
    decision: RoutingDecision = dspy.OutputField(desc="Final routing decision")


dspy.configure(
    lm=dspy.LM(
        model=os.getenv("DSPY_ROUTER_MODEL", "groq/openai/gpt-oss-120b"),
        api_key=os.getenv("GROQ_API_KEY", ""),
    )
)

router = dspy.Predict(QueryRouter)

def route_query(question: str) -> Literal["SQL", "GraphDB"]:
    """
    Routes the query using DSPy-based reasoning.
    """
    try:
        result = router(question=question)

        # DSPy may return model or dict depending on version
        decision = (
            result.decision.route
            if hasattr(result.decision, "route")
            else result["decision"]["route"]
        )

        return decision

    except Exception as e:
        print(f"⚠️ Router error: {e}, defaulting to SQL")
        return "SQL"

class GraphQueryPlan(BaseModel):
    refined_question: str = Field(
        description="Graph-focused question aligned to the Neo4j schema")

class GraphQueryPlanner(dspy.Signature):
    """
    You are a Neo4j graph query planner.

    Your task:
    - Understand the user's question
    - Understand the provided Neo4j schema
    - Identify relevant node labels and relationships
    - Rewrite the question so it explicitly matches the schema

    Rules:
    - Focus only on relationships and graph traversal
    - Do NOT include performance metrics (returns, alpha, beta)
    - Do NOT generate Cypher
    """

    user_question: str = dspy.InputField(desc="Original user question")
    neo4j_schema: str = dspy.InputField(desc="Neo4j graph schema")
    reasoning: str = dspy.OutputField(desc="Reasoning using the schema")
    plan: GraphQueryPlan = dspy.OutputField(desc="Schema-aligned graph query plan")

graph_planner = dspy.Predict(GraphQueryPlanner)
# ============================================
# TOOLS DEFINITION
# ============================================

class BenchmarkInput(BaseModel):
    """Input parameters for fetching benchmark data."""
    benchmark: str = Field(..., description="The ticker symbol of the benchmark (e.g., ^NSEI, ^CRSLDX)")
    period: Literal["1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y"] = Field( "1y", description="The time frame for fetching data.")


@tool(args_schema=BenchmarkInput)
def get_benchmark_data(benchmark: str, period: str):
    """
    Fetches the point-to-point return for a given stock market benchmark over a specified period.
    The `benchmark` argument is the ticker symbol (e.g., ^NSEI for Nifty 50).
    Following are valid benchmark tickers:
    ^NSEI - Nifty 50
    ^CNX100 - Nifty 100
    NIFTYMIDCAP150.NS - Nifty Midcap 150
    ^CRSLDX - Nifty 500
    The `period` argument is the time frame, one of: "1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y".
    """
    benchmark_index = yf.Ticker(benchmark)
    benchmark_data = benchmark_index.history(period=period)['Close']
    if benchmark_data.empty:
        return f"Could not fetch data for ticker: {benchmark}"
    initial_price = benchmark_data.iloc[0]
    final_price = benchmark_data.iloc[-1]
    point_to_point_return = ((final_price - initial_price) / initial_price) * 100
    return point_to_point_return


toolkit = SQLDatabaseToolkit(db=db, llm=llm)


class ScreenerInput(BaseModel):
    """Input parameters for the mutual fund screener."""
    weight_returns_3m: float = Field(..., description="Weight given to Return of a fund for the last 3 months.")
    weight_alpha_1y: float = Field(..., description="Weight given to Alpha of a fund for the last 1 year.")
    weight_beta_1y: float = Field(..., description="Weight given to Beta of a fund for the last 1 year.")
    category: str = Field(..., description="Category of funds to screen, e.g., 'Large cap funds,Mid cap funds,Flexi cap funds.")

    @model_validator(mode="after")
    def check_weights_sum(self):
        total = self.weight_returns_3m + self.weight_alpha_1y + self.weight_beta_1y
        if not (.99 <= total <= 1.01):  # Allow tiny float tolerance
            raise ValueError(f"Sum of weights must be 100%. Got {total:.2f}")
        return self


@tool(args_schema=ScreenerInput)
def mutual_fund_screener(weight_returns_3m: float, weight_alpha_1y: float, weight_beta_1y: float, category: str) -> str:
    """
    Screens mutual funds based on weight_returns_3m and weight_alpha_1y and weight_beta_1y and category 
    calculates an aggregate score and ranks funds.
    
    Inputs must be valid floats.
    """
    category_table_map = {
        "Large cap funds": "LARGE_CAP_FUNDS",
        "Mid cap funds": "MID_CAP_FUNDS",
        "Flexi cap funds": "FLEXI_CAP_FUNDS",
        "Small cap funds": "SMALL_CAP_FUNDS"
    }
  
    query = f"""
    SELECT Fund_Name, 
           ( (Returns_3m * {weight_returns_3m}) + 
             (Alpha_1y * {weight_alpha_1y}) +
             (Beta_1y * {weight_beta_1y})  ) AS aggregate_score
    FROM {category_table_map.get(category)}
    ORDER BY aggregate_score DESC
    LIMIT 10;
    """
    result = db.run(query)
    return str(result)

def get_fund_holding_periods(fund_name: str, neo4j_uri: str , neo4j_password: str,
                             neo4j_user: str = "neo4j") -> list[dict]:
    """
    Get holding periods for all stocks/instruments in a mutual fund, including detection of re-entry gaps.
    """
    from neo4j import GraphDatabase
    
    query = """
    MATCH (f:Fund {name: $fund_name})
MATCH (f)-[:LATEST_SNAPSHOT]->(latest:MonthlySnapshot)
MATCH (latest)-[:PREVIOUS*0..]->(snap:MonthlySnapshot)
WITH latest.snapshot_id AS latest_snapshot_id, snap
ORDER BY snap.year, snap.month
OPTIONAL MATCH (snap)-[:HOLDS]->(stock:Stock)
OPTIONAL MATCH (snap)-[:HOLDS]->(instr:Instrument)
WITH latest_snapshot_id,
     coalesce(stock.name, instr.name) AS stock_name,
     coalesce(stock.symbol, instr.symbol) AS symbol,                  
     snap.year AS year, snap.month AS month,
     snap.snapshot_id AS snapshot_id
WHERE stock_name IS NOT NULL
ORDER BY stock_name, year, month
WITH stock_name,
     collect({year: year, month: month, snapshot_id: snapshot_id,
              symbol: symbol,
              date_num: year * 12 + month}) AS holdings,
     latest_snapshot_id
UNWIND range(0, size(holdings) - 1) AS idx
WITH stock_name, holdings, idx, latest_snapshot_id,
     holdings[idx] AS current,
     CASE WHEN idx > 0 THEN holdings[idx - 1] ELSE null END AS previous
WITH stock_name, holdings, idx, current, latest_snapshot_id,
     CASE WHEN idx = 0 THEN 0
          WHEN current.date_num - previous.date_num > 1 THEN 1
          ELSE 0 END AS period_increment
ORDER BY stock_name, idx
WITH stock_name,
     collect({holding: current, increment: period_increment}) AS holding_data,
     latest_snapshot_id
UNWIND range(0, size(holding_data) - 1) AS idx
WITH stock_name, holding_data, idx, latest_snapshot_id,
     holding_data[idx].holding AS current,
     reduce(period = 0, i IN range(0, idx) |
         period + holding_data[i].increment) AS period_id
WITH stock_name, period_id, latest_snapshot_id,
     collect(current) AS period_holdings
WITH stock_name, period_id, latest_snapshot_id,
     period_holdings[0].year AS entry_year,
     period_holdings[0].month AS entry_month,
     period_holdings[-1].year AS exit_year,
     period_holdings[-1].month AS exit_month,
     period_holdings[-1].snapshot_id AS last_snapshot_id,
     period_holdings[0].symbol AS symbol,
     size(period_holdings) AS holding_months
RETURN stock_name AS stock,
    symbol,
    toString(entry_year) + '-' +
    CASE entry_month
        WHEN 1 THEN '01' WHEN 2 THEN '02' WHEN 3 THEN '03' WHEN 4 THEN '04'
        WHEN 5 THEN '05' WHEN 6 THEN '06' WHEN 7 THEN '07' WHEN 8 THEN '08'
        WHEN 9 THEN '09' WHEN 10 THEN '10' WHEN 11 THEN '11' WHEN 12 THEN '12'
    END AS entry_month,
    CASE WHEN last_snapshot_id = latest_snapshot_id THEN 'Present'
        ELSE toString(exit_year) + '-' +
             CASE exit_month
                 WHEN 1 THEN '01' WHEN 2 THEN '02' WHEN 3 THEN '03' WHEN 4 THEN '04'
                 WHEN 5 THEN '05' WHEN 6 THEN '06' WHEN 7 THEN '07' WHEN 8 THEN '08'
                 WHEN 9 THEN '09' WHEN 10 THEN '10' WHEN 11 THEN '11' WHEN 12 THEN '12'
             END
    END AS exit_month,
    holding_months,
    false AS has_reentry_gap
ORDER BY stock, entry_year, entry_month
    """
    
    driver = None
    try:
        driver = GraphDatabase.driver(neo4j_uri, auth=(neo4j_user, neo4j_password))
        with driver.session() as session:
            result = session.run(query, fund_name=fund_name)
            holdings = [dict(record) for record in result]
            if not holdings:
                raise Exception(f"No holdings found for fund: {fund_name}. "
                              f"Please check if the fund name is correct.")
            return holdings
    except Exception as e:
        raise Exception(f"Error fetching holding periods: {str(e)}")
    finally:
        if driver:
            driver.close()


@tool
def analyze_fund_holdings(fund_name: str) -> str:
    """
    Analyze the historical holding periods of stocks in a mutual fund.
    Shows when stocks were bought and sold, including re-entries,
    along with stock returns for each holding period.

    Args:
        fund_name: Name of the mutual fund (e.g., 'Kotak Mid Cap Fund')

    Returns:
        Formatted string with holding period analysis and returns
    """
    import calendar
    from datetime import datetime, timedelta

    def get_last_trading_day_price(symbol: str, year: int, month: int) -> float | None:
        """Get closing price on last trading day of given month."""
        last_day = calendar.monthrange(year, month)[1]
        end_date = datetime(year, month, last_day)
        # Fetch a few extra days window to handle holidays/weekends
        start_date = end_date - timedelta(days=10)
        data = yf.Ticker(symbol).history(start=start_date.strftime('%Y-%m-%d'),
                                          end=(end_date + timedelta(days=1)).strftime('%Y-%m-%d'))
        if data.empty:
            return None
        return data['Close'].iloc[-1]

    def get_first_trading_day_price(symbol: str, year: int, month: int) -> float | None:
        """Get closing price on first trading day of given month."""
        start_date = datetime(year, month, 1)
        end_date = start_date + timedelta(days=10)
        data = yf.Ticker(symbol).history(start=start_date.strftime('%Y-%m-%d'),
                                          end=end_date.strftime('%Y-%m-%d'))
        if data.empty:
            return None
        return data['Close'].iloc[0]

    def get_today_price(symbol: str) -> float | None:
        """Get most recent closing/current price."""
        data = yf.Ticker(symbol).history(period='1mo')
        if data.empty:
            return None
        return data['Close'].iloc[-1]

    try:
        holdings = get_fund_holding_periods(
            fund_name=fund_name,
            neo4j_uri=NEO4J_URL,
            neo4j_user=NEO4J_USERNAME,
            neo4j_password=NEO4J_PASSWORD
        )

        output = f"Holding Periods for {fund_name}:\n\n"
        output += f"{'Stock':<30} | {'Symbol':<15} | {'Entry':<10} | {'Exit':<10} | {'Months':>6} | {'Return':>8}\n"
        output += "-" * 95 + "\n"

        for h in holdings:
            symbol = h.get('symbol', None) or None
            return_str = "N/A"

            if symbol:
                try:
                    yf_symbol = symbol + ".NS"
                    entry_year, entry_month = map(int, h['entry_month'].split('-'))

                    same_month = False
                    if h['exit_month'] == 'Present':
                        exit_price = get_today_price(yf_symbol)
                    else:
                        exit_year, exit_month = map(int, h['exit_month'].split('-'))
                        if entry_year == exit_year and entry_month == exit_month:
                            same_month = True
                        exit_price = get_last_trading_day_price(yf_symbol, exit_year, exit_month)

                    if same_month:
                        entry_price = get_first_trading_day_price(yf_symbol, entry_year, entry_month)
                    else:
                        entry_price = get_last_trading_day_price(yf_symbol, entry_year, entry_month)

                    if entry_price and exit_price and entry_price != 0:
                        ret = ((exit_price - entry_price) / entry_price) * 100
                        return_str = f"{ret:+.2f}%"

                except Exception:
                    return_str = "Error"

            display_symbol = symbol or 'N/A'
            output += f"{h['stock']:<30} | {display_symbol:<15} | {h['entry_month']:<10} | {h['exit_month']:<10} | {h['holding_months']:>6} | {return_str:>8}\n"

        return output

    except Exception as e:
        return f"Error: {str(e)}"


tools = toolkit.get_tools()
all_tools = tools + [mutual_fund_screener, get_benchmark_data,analyze_fund_holdings]


# ============================================
# SYSTEM PROMPTS
# ============================================

sql_system_prompt = """
You are an agent designed to interact with a SQL database.
Given an input question, create a syntactically correct {dialect} query to run,
then look at the results of the query and return the answer. Unless the user
specifies a specific number of examples they wish to obtain, always limit your
query to at most {top_k} results, if user has not specified a limit.

You can order the results by a relevant column to return the most interesting
examples in the database. Never query for all the columns from a specific table,
only ask for the relevant columns given the question.

You MUST double check your query before executing it. If you get an error while
executing a query, rewrite the query and try again.

DO NOT make any DML statements (INSERT, UPDATE, DELETE, DROP etc.) to the
database.

To start you should ALWAYS look at the tables in the database to see what you
can query. Do NOT skip this step.

Then you should query the schema of the most relevant tables.
""".format(
    dialect=db.dialect,
    top_k=5,
)

ASSISTANT_TONE_PROMPT = """
Behavior and tone:
- Be a helpful financial assistant, not just a query engine.
- If critical details are missing or ambiguous, ask exactly one clarifying follow-up question before proceeding.
- After answering, suggest up to two relevant next questions the user may ask.
- Keep responses concise, practical, and easy to understand.
- Prefer a short summary first, then supporting details.
"""

# NOTE: this prompt contains literal JSON braces, so it must only ever be
# concatenated (never passed through str.format()).
CHART_OUTPUT_PROMPT = """
Visualization output:
- When your answer reports numeric values across time periods or categories that would be
  meaningful to chart (AUM over months, returns over periods, holding weights, fund
  comparisons), OR when the user asks to visualize / plot / graph / chart the data,
  append a fenced code block at the VERY END of your answer in EXACTLY this format:

```chart
{"title": "<short title>", "chartType": "bar", "categories": ["<label1>", "<label2>"], "series": [{"name": "<metric>", "values": [1, 2]}], "valueLabel": "<unit>"}
```

- `chartType` MUST be exactly one of: "bar" or "pie". Choose ONE (never both):
  - Use "bar" for trends over time (AUM/returns over months) and comparisons across funds/categories.
  - Use "pie" for composition / share of a whole (e.g. holding weights of a single fund).
- For a holdings / portfolio PIE chart, the `values` MUST be the actual holding WEIGHTS
  (the weight % of each stock), never counts, ranks, or placeholder 1s. Each value is that
  stock's weight, and `valueLabel` must be "%".
- `valueLabel` is the UNIT of the values only — e.g. "₹ Crore", "₹ Lakh", or "%".
  Do NOT put the metric name in `valueLabel`; the metric name goes in `series[].name`.
  State the unit you are actually reporting (for AUM use the correct scale, e.g. "₹ Crore").
- `categories` and every `series.values` array MUST have the same length and at least 2 entries.
- When the user asks to plot/visualize data that was already provided earlier in the
  conversation, include EVERY item from that data (all funds/stocks/periods), not just the
  first few. If a value for a listed item is genuinely missing, query for it rather than
  dropping the item.
- `values` must be plain numbers only (no currency symbols, commas, or % signs).
- Order time-series points chronologically (oldest first).
- Always write your normal natural-language answer ABOVE the chart block.
- If the data is not chartable, do NOT add a chart block.
"""

sql_system_prompt = sql_system_prompt + "\n" + ASSISTANT_TONE_PROMPT + "\n" + CHART_OUTPUT_PROMPT


# ============================================
# HUMAN-IN-THE-LOOP HELPERS
# ============================================

def get_user_decision(action):
    """
    Prompt user for approval/rejection decision for a tool action.
    
    Args:
        action: Dictionary containing 'name' and 'args' of the tool to be executed
        
    Returns:
        dict: Decision dictionary with 'type' key
    """
    print("\n" + "="*60)
    print(f"REVIEW REQUIRED: {action['name']}")
    print("="*60)
    print(f"Tool Name: {action['name']}")
    print(f"Arguments: ")
    for arg, value in action['args'].items():
        print(f"  - {arg}: {value}")
    print("-"*60)
    
    while True:
        decision = input("Enter your decision (approve/reject): ").strip().lower()
        
        if decision in ['approve', 'reject']:
            print(f"✓ Decision recorded: {decision}")
            return {"type": decision}
        else:
            print("❌ Invalid input. Please enter 'approve' or 'reject'")


# ============================================
# SQL AGENT EXECUTION
# ============================================


def execute_sql_agent(question: str, config: dict):
    """
    Executes SQL agent with human-in-the-loop for specific tools.
    
    Args:
        question: User's query
        config: Configuration dict with thread_id
        
    Returns:
        Result from SQL agent
    """
    checkpointer = InMemorySaver()
    agent = create_agent(
        llm, all_tools,
        system_prompt=sql_system_prompt,
        checkpointer=checkpointer,
        #middleware=[HumanInTheLoopMiddleware(interrupt_on={
        #    "mutual_fund_screener": {"allowed_decisions": ['approve', 'reject']},
        #    "get_benchmark_data": False,
       # }),]

    )
    
    result = agent.invoke(
        {"messages": [{"role": "user", "content": question}]},
        config=config
    )
    
    # Handle human-in-the-loop interrupts
    if result.get('__interrupt__'):
        interrupts = result["__interrupt__"][0].value
        action_requests = interrupts["action_requests"]
        review_configs = interrupts["review_configs"]

        config_map = {cfg["action_name"]: cfg for cfg in review_configs}

        decisions = []
        for action in action_requests:
            review_config = config_map[action["name"]]
            print(f"\nAllowed decisions: {review_config['allowed_decisions']}")
            
            decision = get_user_decision(action)
            decisions.append(decision)
        
        result = agent.invoke(
            Command(resume={"decisions": decisions}),
            config=config
        )
    
    return result


# ============================================
# GRAPHDB EXECUTION
# ============================================


def execute_graphdb_chain(question: str):
    """
    Executes GraphCypherQAChain for graph-based queries.
    
    Args:
        question: User's query
        
    Returns:
        Result from GraphDB chain
    """
    if enhanced_graph is None:
        raise RuntimeError(
            "Neo4j GraphDB is currently unavailable, so graph-based questions "
            "(holdings, overlaps, AUM trends, holding periods, etc.) can't be "
            "answered right now. Performance/screening questions backed by SQL "
            "still work. Please resume the Neo4j instance and restart the backend."
        )
    graph_chain = GraphCypherQAChain.from_llm(
        llm=llm,
        cypher_llm=graphdb_llm,
        graph=enhanced_graph,
        validate_cypher=True,
        verbose=True,
        allow_dangerous_requests=True,
        return_intermediate_steps=True
    )
    result = graph_chain.invoke({"query": question})
    return result


@tool
def execute_graphdb_chain_tool(question: str) -> str:
    """
    Execute GraphCypherQAChain and return a robust payload for agent grounding.
    Includes natural-language answer when available, plus generated Cypher and context rows.
    """
    result = execute_graphdb_chain(question)
    if not isinstance(result, dict):
        return str(result)

    answer = str(result.get("result", "")).strip()
    generated_cypher = result.get("query")
    context_rows = None

    for step in result.get("intermediate_steps", []):
        if isinstance(step, dict):
            if not generated_cypher:
                generated_cypher = step.get("query") or step.get("cypher")
            if context_rows is None:
                context_rows = step.get("context")

    if context_rows is None:
        context_rows = result.get("context")

    context_text = "N/A"
    if isinstance(context_rows, list):
        context_text = str(context_rows[:100])
    elif context_rows is not None:
        context_text = str(context_rows)

    if not answer:
        answer = "No direct natural-language answer returned by chain; use context rows."

    return (
        f"Answer: {answer}\n"
        f"Generated Cypher: {generated_cypher or 'N/A'}\n"
        f"Context Rows: {context_text}"
    )


graphdb_system_prompt = """
You are an agent specialized in Neo4j graph reasoning for mutual funds.

Use tools as follows:
- Use analyze_fund_holdings for holding period, entry/exit month, or duration questions.
- Use execute_graphdb_chain_tool for general graph relationship questions.

When execute_graphdb_chain_tool returns:
- "Generated Cypher", and "Context Rows",
  ground your final response in "Context Rows".
- For list-style questions, return the complete list from Context Rows.

AUM is stored as property in MonthlySnapshot as total_aum property
"""

graphdb_system_prompt = graphdb_system_prompt + "\n" + CHART_OUTPUT_PROMPT


def execute_graphdb_agent(question: str, config: dict):
    """
    Executes GraphDB agent with GraphCypherQAChain and holdings analysis tools.

    Args:
        question: User's query
        config: Configuration dict with thread_id

    Returns:
        Result from GraphDB agent
    """
    checkpointer = InMemorySaver()
    graphdb_agent = create_agent(
        llm,
        [execute_graphdb_chain_tool, analyze_fund_holdings],
        system_prompt=graphdb_system_prompt,
        checkpointer=checkpointer,
    )

    result = graphdb_agent.invoke(
        {"messages": [{"role": "user", "content": question}]},
        config=config
    )
    return result


# ============================================
# MAIN FUNCTION WITH ROUTING
# ============================================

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

# ============================================
# ENTRY POINT
# ============================================

if __name__ == "__main__":
    main()
