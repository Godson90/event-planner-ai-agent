"""
Article Writer Crew
A content generation workflow using CrewAI with planner, writer, and editor agents.
"""
import os
import re
import sys
import logging
from pathlib import Path
from datetime import datetime
from typing import Optional

from crewai import Crew, Process
from rich.console import Console
from rich.markdown import Markdown

from Agents import Agents
from Task import ContentTasks

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def slugify(text: str, max_length: int = 50) -> str:
    """
    Convert text to a safe filename slug.

    Args:
        text: The text to slugify
        max_length: Maximum length of the slug

    Returns:
        A filesystem-safe string
    """
    # Convert to lowercase and replace spaces/special chars with hyphens
    slug = re.sub(r'[^\w\s-]', '', text.lower())
    slug = re.sub(r'[-\s]+', '-', slug).strip('-')
    return slug[:max_length]


def validate_api_key() -> bool:
    """
    Check if required API keys are configured.

    Returns:
        True if API key is present, False otherwise
    """
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        logger.error("OPENAI_API_KEY is not set in the environment.")
        return False
    return True


def get_output_directory() -> Path:
    """
    Determine the output directory for generated content.
    Uses project-relative path for portability.

    Returns:
        Path object for the output directory
    """
    # Use project-relative path
    project_root = Path(__file__).parent
    output_dir = project_root / "Result"
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


def save_result(content: str, topic: str, output_dir: Path) -> Optional[Path]:
    """
    Save generated content to a markdown file.

    Args:
        content: The content to save
        topic: The topic name for filename generation
        output_dir: Directory where file should be saved

    Returns:
        Path to saved file, or None if save failed
    """
    try:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"{timestamp}_{slugify(topic)}.md"
        output_path = output_dir / filename

        # Create header with metadata
        header = (
            f"# {topic}\n\n"
            f"**Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
            f"---\n\n"
        )

        output_path.write_text(header + content, encoding="utf-8")
        logger.info(f"Content saved to: {output_path}")
        return output_path

    except OSError as e:
        logger.error(f"Failed to write file: {e}")
        return None


def get_user_input() -> tuple[str, bool]:
    """
    Prompt user for topic and save preference.

    Returns:
        Tuple of (topic, should_save_to_file)
    """
    console = Console()

    # Get topic with validation
    while True:
        topic = input("\n📝 What topic do you wish to write about? ").strip()
        if topic:
            break
        console.print("[yellow]⚠️  Topic cannot be empty. Please try again.[/yellow]")

    # Get save preference
    save_choice = input("💾 Write result to file? (y/n) [default: y]: ").strip().lower()
    should_save = save_choice in {"y", "yes", "1", "true", "t", ""}

    return topic, should_save


def initialize_crew() -> Crew:
    """
    Initialize and configure the Article Writer Crew.

    Returns:
        Configured Crew instance
    """
    logger.info("Initializing agents and tasks...")

    # Initialize agents once
    agents = Agents()
    planner = agents.planner()
    writer = agents.writer()
    editor = agents.editor()

    # Initialize tasks with proper context chaining
    content_tasks = ContentTasks()
    tasks = content_tasks.all()

    logger.info(f"Crew initialized with {len(tasks)} tasks")

    return Crew(
        agents=[planner, writer, editor],
        tasks=tasks,
        process=Process.sequential,
        verbose=True,  # Enable for debugging; set to False in production
    )


def run_crew(crew: Crew, topic: str) -> str:
    """
    Execute the crew workflow.

    Args:
        crew: The configured Crew instance
        topic: The topic to write about

    Returns:
        Generated content as string

    Raises:
        Exception: If crew execution fails
    """
    logger.info(f"Starting crew execution for topic: '{topic}'")

    try:
        result = crew.kickoff(inputs={"topic": topic})
        logger.info("Crew execution completed successfully")

        # Ensure result is string
        return str(result) if not isinstance(result, str) else result

    except Exception as e:
        logger.error(f"Crew execution failed: {e}", exc_info=True)
        raise


def main() -> int:
    """
    Main entry point for the Article Writer Crew application.

    Returns:
        Exit code (0 for success, 1 for failure)
    """
    console = Console()

    try:
        # Validate environment
        if not validate_api_key():
            console.print("[red]❌ Missing required API key. Exiting.[/red]")
            return 1

        # Get user input
        topic, should_save = get_user_input()

        # Initialize crew
        crew = initialize_crew()

        # Execute workflow
        console.print(f"\n[cyan]🚀 Generating content for: '{topic}'...[/cyan]\n")
        result = run_crew(crew, topic)

        # Display result
        console.print("\n[green]✅ Content generated successfully![/green]\n")
        console.print("[bold]═" * 80 + "[/bold]")
        console.print(Markdown(result))
        console.print("[bold]═" * 80 + "[/bold]\n")

        # Save if requested
        if should_save:
            output_dir = get_output_directory()
            saved_path = save_result(result, topic, output_dir)

            if saved_path:
                console.print(f"[green]💾 Saved to: {saved_path}[/green]")
            else:
                console.print("[yellow]⚠️  Failed to save file[/yellow]")

        return 0

    except KeyboardInterrupt:
        console.print("\n[yellow]⚠️  Operation cancelled by user[/yellow]")
        return 130

    except Exception as e:
        console.print(f"\n[red]❌ Error: {e}[/red]")
        logger.error("Application error", exc_info=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())