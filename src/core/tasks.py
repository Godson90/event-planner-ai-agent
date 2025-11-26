"""Task factory classes for creating AI agent tasks."""
from typing import List
from crewai import Task
from crewai_tools import ScrapeWebsiteTool, DirectoryReadTool, FileReadTool

from config.settings import task_config
from src.core.agents import Agents, JobAgents
from src.tools.sentiment import SentimentAnalysis
from src.core.models import VenueDetails
from src.tools.custom_search import CustomSerperTool


class ContentTasks:
    """
    Factory that builds and holds the three CrewAI tasks for content workflow:
    - plan_task  -> planner agent
    - write_task -> writer agent (depends on plan_task)
    - edit_task  -> editor agent (depends on write_task)

    The {topic} placeholder in descriptions is filled by Crew inputs at kickoff.
    """

    def __init__(self, use_perplexity_mcp: bool | None = None) -> None:
        """Initialize ContentTasks with agents and task configurations."""
        self._agents = Agents(use_perplexity_mcp=use_perplexity_mcp)

        # Build tasks and wire up contexts in order
        self.plan_task: Task = Task(
            config=task_config()['plan_task'],
            agent=self._agents.planner(),
        )

        self.write_task: Task = Task(
            config=task_config()['write_task'],
            agent=self._agents.writer(),
            context=[self.plan_task],
        )

        self.edit_task: Task = Task(
            config=task_config()['edit_task'],
            agent=self._agents.editor(),
            context=[self.write_task],
        )

    def all(self) -> List[Task]:
        """Return tasks in execution order (plan → write → edit)."""
        return [self.plan_task, self.write_task, self.edit_task]


class SupportTask:
    """
    Factory for customer support workflow tasks:
    - inquiry_task -> support agent
    - quality_assurance_task -> QA agent (depends on inquiry_task)
    """

    def __init__(
        self,
        website_url: str = "https://www.defenstack.com",
        use_perplexity_mcp: bool | None = None,
    ) -> None:
        """Initialize SupportTask with agents and tools.

        Args:
            website_url: URL for the scraping tool (default: https://www.defenstack.com)
        """
        self._agents = Agents(use_perplexity_mcp=use_perplexity_mcp)
        self._scrape_website_tool = ScrapeWebsiteTool(website_url=website_url)

        self.inquiry_task: Task = Task(
            config=task_config()['inquiry_task'],
            tools=[self._scrape_website_tool],
            agent=self._agents.support_agent(),
        )

        self.quality_assurance_task: Task = Task(
            config=task_config()['quality_assurance_task'],
            agent=self._agents.support_quality_assurance_agent(),
            context=[self.inquiry_task],
        )

    def all(self) -> List[Task]:
        """Return tasks in execution order (inquiry → quality_assurance)."""
        return [self.inquiry_task, self.quality_assurance_task]


class CustomerOutreach:
    """
    Factory for customer outreach workflow tasks:
    - lead_profiling_task -> sales rep agent
    - personalized_outreach_task -> lead sales rep agent (depends on lead_profiling_task)
    """

    def __init__(
        self,
        instructions_directory: str = './data/instructions',
        use_perplexity_mcp: bool | None = None,
    ) -> None:
        """Initialize CustomerOutreach with agents and tools.

        Args:
            instructions_directory: Directory path for instructions
        """
        self._agents = Agents(use_perplexity_mcp=use_perplexity_mcp)
        self._directory_read_tool = DirectoryReadTool(directory=instructions_directory)
        self._file_read_tool = FileReadTool()

        try:
            self._search_tool = CustomSerperTool()
        except Exception as e:
            print(f"Warning: Search tool initialization failed: {e}")
            self._search_tool = None

        self._sentiment_analysis_tool = SentimentAnalysis()

        self.lead_profiling_task = Task(
            config=task_config()['lead_profiling_task'],
            tools=[self._directory_read_tool, self._file_read_tool, self._search_tool],
            agent=self._agents.sales_rep_agent(),
        )

        self.personalized_outreach_task = Task(
            config=task_config()['personalized_outreach_task'],
            tools=[self._sentiment_analysis_tool, self._search_tool],
            agent=self._agents.lead_sales_rep_agent(),
            context=[self.lead_profiling_task],
        )

    def all(self) -> List[Task]:
        """Return tasks in execution order (lead_profiling → personalized_outreach)."""
        return [self.lead_profiling_task, self.personalized_outreach_task]


class EventPlanner:
    """
    Factory for event planning workflow tasks:
    - venue_task -> venue coordinator agent
    - marketing_task -> marketing agent
    - logistics_task -> logistics manager agent (async)
    """

    def __init__(self, use_perplexity_mcp: bool | None = None) -> None:
        """Initialize EventPlanner with agents and task configurations."""
        self._agents = Agents(use_perplexity_mcp=use_perplexity_mcp)

        self.venue_task = Task(
            config=task_config()['venue_task'],
            human_input=False,
            agent=self._agents.venue_cordinator_agent(),
        )

        self.marketing_task = Task(
            config=task_config()['marketing_task'],
            output_file="Result/marketing_report.md",
            agent=self._agents.marketing_communication_agent(),
        )

        self.logistics_task = Task(
            config=task_config()['logistic_task'],
            human_input=False,
            context=[self.venue_task],  # Include venue task output in context
            agent=self._agents.logistic_manager_agent(),
        )

        self.vendor_outreach_task = Task(
            config=task_config()['vendor_outreach_task'],
            human_input=False,
            agent=self._agents.vendor_outreach_coordinator_agent(),
        )

    def all(self) -> List[Task]:
        """Return all tasks (venue, marketing, logistics, vendor_outreach)."""
        return [self.venue_task, self.marketing_task, self.logistics_task, self.vendor_outreach_task]


class JobApplication:
    """
    Factory for job application workflow tasks:
    - research_task -> resume researcher agent (async)
    - profile_task -> profiler agent (async)
    - resume_strategy_task -> resume strategist agent (depends on research + profile)
    - interview_preparation_task -> interview prep agent (depends on all previous tasks)
    """

    def __init__(self) -> None:
        """Initialize JobApplication with agents and task configurations."""
        self._agents = JobAgents()

        self.research_task = Task(
            config=task_config()['research_task'],
            agent=self._agents.resume_researcher_agent(),
            async_execution=True
        )

        self.profile_task = Task(
            config=task_config()['profile_task'],
            agent=self._agents.profiler_agent(),
            async_execution=True
        )

        self.resume_strategy_task = Task(
            config=task_config()['resume_strategy_task'],
            output_file="outputs/jobs/tailored_resume.md",
            context=[self.research_task, self.profile_task],
            agent=self._agents.resume_strategist_agent()
        )

        self.interview_preparation_task = Task(
            config=task_config()['interview_preparation_task'],
            output_file="outputs/jobs/interview_materials.md",
            context=[self.research_task, self.profile_task, self.resume_strategy_task],
            agent=self._agents.interview_preparation_agent()
        )

    def all(self) -> List[Task]:
        """Return tasks in execution order."""
        return [
            self.research_task,
            self.profile_task,
            self.resume_strategy_task,
            self.interview_preparation_task
        ]
