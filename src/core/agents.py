"""Agent factory classes for creating AI agents with shared LLM configuration.

This module now prefers Perplexity as the LLM backend when the
PERPLEXITY_API_KEY environment variable is configured. If it is not set,
we fall back to the default OpenAI-backed configuration.
"""
from __future__ import annotations
import os
from typing import Optional
from crewai import Agent, LLM
from crewai_tools import ScrapeWebsiteTool, FileReadTool, MDXSearchTool

from config.settings import config
from src.tools.custom_search import CustomSerperTool
from src.tools.google_places import GooglePlacesVenueSearchTool
from src.tools.perplexity_mcp import PerplexityMCPVenueSearchTool
from src.tools.resilient_venue_search import ResilientVenueSearchTool


class Agents:
    """Factory that builds shared LLM and returns role-specific Agents."""

    def __init__(
        self,
        model: str = None,
        temperature: float = 1.0,
        api_key: Optional[str] = None,
        use_perplexity_mcp: Optional[bool] = None,
    ):
        """Initialize Agents factory with shared LLM configuration.

        Args:
            model: Base LLM model name (default: from env OPENAI_MODEL or gpt-4o-mini)
            temperature: LLM temperature for response randomness (default: 1.0)
            api_key: API key for the base LLM (default: from env OPENAI_API_KEY)
        """
        # IMPORTANT:
        # ----------
        # We previously tried to use Perplexity as a drop-in replacement for the
        # base LLM by configuring crewai.LLM with PERPLEXITY_API_KEY and
        # PERPLEXITY_API_BASE. However, CrewAI's internal message construction
        # currently produces payloads that Perplexity rejects with
        # `invalid_message` errors such as:
        #
        #   {"error": {"message": "Last message must have role user or tool.", ...}}
        #
        # Because that behavior lives inside the crewai library (not this
        # repository), the safest fix here is to keep the core multi-agent
        # crews on the default OpenAI-compatible backend, and only use
        # Perplexity in the places where we control the API calls directly
        # (e.g. follow-up answers and the MCP venue search tool).
        #
        # If you explicitly want to experiment with Perplexity as the primary
        # LLM for crews in the future, set USE_PERPLEXITY_LLM_FOR_CREW to a
        # truthy value and ensure your crewai version is compatible.
        use_perplexity_llm = os.getenv("USE_PERPLEXITY_LLM_FOR_CREW")
        use_perplexity_llm = bool(
            use_perplexity_llm
            and use_perplexity_llm.lower() in ("1", "true", "yes", "on")
        )

        perplexity_api_key = os.getenv("PERPLEXITY_API_KEY") if use_perplexity_llm else None

        if use_perplexity_llm and perplexity_api_key:
            # Experimental path: use Perplexity as the crew LLM backend.
            self.llm = LLM(
                model=model or os.getenv("PERPLEXITY_MODEL", "sonar-small-chat"),
                temperature=temperature,
                api_key=api_key or perplexity_api_key,
                base_url=os.getenv("PERPLEXITY_API_BASE", "https://api.perplexity.ai"),
            )
        else:
            # Default and stable path: use the OpenAI-compatible backend that
            # CrewAI is designed and tested against.
            self.llm = LLM(
                model=model or os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                temperature=temperature,
                api_key=api_key or os.getenv("OPENAI_API_KEY"),
            )

        # Determine whether to use Perplexity MCP-based tools
        env_use_mcp = os.getenv("USE_PERPLEXITY_MCP")
        if use_perplexity_mcp is not None:
            self.use_perplexity_mcp = use_perplexity_mcp
        elif env_use_mcp is not None:
            self.use_perplexity_mcp = env_use_mcp.lower() in ("1", "true", "yes", "on")
        else:
            self.use_perplexity_mcp = False

        # Initialize tools with proper error handling
        try:
            self.search_tool = CustomSerperTool()
        except Exception as e:
            print(f"Warning: Search tool initialization failed: {e}")
            print("Please set SERPER_API_KEY in your .env file")
            self.search_tool = None

        # Resilient venue search tool (preferred entrypoint for venue discovery)
        self.resilient_venue_search_tool: Optional[BaseTool] = None
        try:
            self.resilient_venue_search_tool = ResilientVenueSearchTool()
        except Exception as e:
            print(f"Warning: ResilientVenueSearchTool initialization failed: {e}")
            self.resilient_venue_search_tool = None

        # Perplexity MCP-based venue & vendor discovery (optional, still exposed)
        self.venue_search_tool = None
        if self.use_perplexity_mcp:
            try:
                self.venue_search_tool = PerplexityMCPVenueSearchTool()
            except Exception as e:
                print(
                    f"Warning: Perplexity MCP venue search tool initialization failed: {e}"
                )
                print(
                    "Set PERPLEXITY_MCP_SERVER_URL (and optionally "
                    "PERPLEXITY_MCP_TOOL_NAME) in your .env file to enable it."
                )
                self.venue_search_tool = None

        # Optional fallback: Google Places venue search (requires GOOGLE_PLACES_API_KEY)
        env_use_google_places = os.getenv("USE_GOOGLE_PLACES")
        if env_use_google_places is not None:
            use_google_places = env_use_google_places.lower() in ("1", "true", "yes", "on")
        else:
            use_google_places = True

        self.google_places_tool = None
        if use_google_places:
            try:
                self.google_places_tool = GooglePlacesVenueSearchTool()
            except Exception as e:
                print(f"Warning: Google Places tool initialization failed: {e}")
                print("Set GOOGLE_PLACES_API_KEY in your .env file to enable it.")
                self.google_places_tool = None

        self.scrape_website_tool = ScrapeWebsiteTool()
        self.read_resume = FileReadTool(file_path="./resume.md")

    def planner(self) -> Agent:
        """Create Content Planner agent for article planning."""
        return Agent(
            config=config()['article_planner_agent'],
            llm=self.llm,
        )

    def writer(self) -> Agent:
        """Create Content Writer agent for article writing."""
        return Agent(
            config=config()['writer_agent'],
            llm=self.llm,
        )

    def editor(self) -> Agent:
        """Create Editor agent for content polishing."""
        return Agent(
            config=config()['editor_agent'],
            llm=self.llm,
        )

    def support_agent(self) -> Agent:
        """Create Support Representative agent."""
        return Agent(
            config=config()['support_agent'],
            llm=self.llm,
        )

    def support_quality_assurance_agent(self) -> Agent:
        """Create Support QA agent."""
        return Agent(
            config=config()['support_quality_assurance_agent'],
            llm=self.llm,
        )

    def sales_rep_agent(self) -> Agent:
        """Create Sales Representative agent."""
        return Agent(
            config=config()['sales_rep_agent'],
            llm=self.llm
        )

    def lead_sales_rep_agent(self) -> Agent:
        """Create Lead Sales Representative agent."""
        return Agent(
            config=config()['lead_sales_rep_agent'],
            llm=self.llm
        )

    def venue_cordinator_agent(self) -> Agent:
        """Create Venue Coordinator agent with search and scraping tools."""
        tools = [self.scrape_website_tool]

        # Prefer resilient venue search as the primary entrypoint
        if self.resilient_venue_search_tool:
            tools.insert(0, self.resilient_venue_search_tool)
        # Still expose Perplexity MCP and Google Places separately so the
        # agent can reason about them when needed.
        if self.venue_search_tool:
            tools.insert(0, self.venue_search_tool)
        if self.google_places_tool:
            tools.insert(0, self.google_places_tool)
        if self.search_tool:
            tools.insert(0, self.search_tool)

        return Agent(
            config=config()['venue_coordinator_agent'],
            tools=tools,
            llm=self.llm,
        )

    def logistic_manager_agent(self) -> Agent:
        """Create Logistics Manager agent with search and scraping tools."""
        tools = [self.scrape_website_tool]

        # Let logistics also see venue options when reasoning about budget.
        # Prefer the resilient tool, but still expose others.
        if self.resilient_venue_search_tool:
            tools.insert(0, self.resilient_venue_search_tool)
        if self.venue_search_tool:
            tools.insert(0, self.venue_search_tool)
        if self.google_places_tool:
            tools.insert(0, self.google_places_tool)
        if self.search_tool:
            tools.insert(0, self.search_tool)

        return Agent(
            config=config()['logistic_manager_agent'],
            tools=tools,
            llm=self.llm,
        )

    def marketing_communication_agent(self) -> Agent:
        """Create Marketing & Communications agent with search and scraping tools."""
        tools = [self.scrape_website_tool]
        if self.search_tool:
            tools.insert(0, self.search_tool)

        return Agent(
            config=config()['marketing_communication_agent'],
            tools=tools,
            llm=self.llm,
        )

    def vendor_outreach_coordinator_agent(self) -> Agent:
        """Create Vendor Outreach Coordinator agent with search and scraping tools."""
        tools = [self.scrape_website_tool]
        if self.search_tool:
            tools.insert(0, self.search_tool)

        return Agent(
            config=config()['vendor_outreach_coordinator_agent'],
            tools=tools,
            llm=self.llm,
        )


class JobAgents:
    """Factory for job application crew agents."""

    def __init__(
        self,
        model: str = None,
        temperature: float = 0.5,
        api_key: Optional[str] = None,
    ):
        """Initialize JobAgents factory with shared LLM configuration.

        Args:
            model: Base LLM model name (default: from env or gpt-4o-mini)
            temperature: LLM temperature (default: 0.5 for more focused responses)
            api_key: API key for the base LLM (default: from env)
        """
        # See Agents.__init__ for rationale. We avoid using Perplexity as a
        # drop-in crew LLM by default due to stricter message validation on
        # their side. Job-related crews therefore default to the same OpenAI
        # backend unless explicitly overridden.
        use_perplexity_llm = os.getenv("USE_PERPLEXITY_LLM_FOR_CREW")
        use_perplexity_llm = bool(
            use_perplexity_llm
            and use_perplexity_llm.lower() in ("1", "true", "yes", "on")
        )

        perplexity_api_key = os.getenv("PERPLEXITY_API_KEY") if use_perplexity_llm else None

        if use_perplexity_llm and perplexity_api_key:
            self.llm = LLM(
                model=model or os.getenv("PERPLEXITY_MODEL", "sonar-small-chat"),
                temperature=temperature,
                api_key=api_key or perplexity_api_key,
                base_url=os.getenv("PERPLEXITY_API_BASE", "https://api.perplexity.ai"),
            )
        else:
            self.llm = LLM(
                model=model or os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                temperature=temperature,
                api_key=api_key or os.getenv("OPENAI_API_KEY"),
            )

        # Initialize tools with proper error handling
        try:
            self.search_tool = CustomSerperTool()
        except Exception as e:
            print(f"Warning: Search tool initialization failed: {e}")
            print("Please set SERPER_API_KEY in your .env file")
            self.search_tool = None

        self.scrape_website_tool = ScrapeWebsiteTool()
        self.read_resume = FileReadTool(file_path="./resume.md")

        try:
            self.semantic_search_resume = MDXSearchTool(mdx="resume.md")
        except Exception as e:
            print(f"Warning: MDXSearchTool initialization failed: {e}")
            self.semantic_search_resume = None

    def resume_researcher_agent(self) -> Agent:
        """Create Resume Researcher agent for job posting analysis."""
        return Agent(
            config=config()['resume_research_agent'],
            tools=[self.scrape_website_tool, self.search_tool],
            verbose=True,
            llm=self.llm,
        )

    def profiler_agent(self) -> Agent:
        """Create Personal Profiler agent for candidate analysis."""
        return Agent(
            config=config()['profiler_agent'],
            tools=[
                self.scrape_website_tool,
                self.search_tool,
                self.read_resume,
                self.semantic_search_resume
            ],
            verbose=True,
            llm=self.llm,
        )

    def resume_strategist_agent(self) -> Agent:
        """Create Resume Strategist agent for resume tailoring."""
        return Agent(
            config=config()['resume_strategist_agent'],
            tools=[
                self.scrape_website_tool,
                self.search_tool,
                self.read_resume,
                self.semantic_search_resume
            ],
            verbose=True,
            llm=self.llm,
        )

    def interview_preparation_agent(self) -> Agent:
        """Create Interview Preparation agent for interview coaching."""
        return Agent(
            config=config()['interview_prep_agent'],
            tools=[
                self.scrape_website_tool,
                self.search_tool,
                self.read_resume,
                self.semantic_search_resume
            ],
            verbose=True,
            llm=self.llm,
        )
