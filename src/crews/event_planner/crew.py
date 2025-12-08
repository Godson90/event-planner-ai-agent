import json
import os
from typing import Dict, Any, Optional
from datetime import datetime
from crewai import Crew
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Prompt, IntPrompt, Confirm
from src.core.agents import Agents
from src.core.tasks import EventPlanner
from src.utils.logger import LOGGER
from src.utils.document_generator import generate_documents
from src.utils.markdown_to_html import markdown_to_html

# Initialize logger
logger = LOGGER


def get_user_input() -> Dict[str, Any]:
    """
    Prompt user for event details.

    Returns:
        Dictionary containing event information from user input
    """
    console = Console()
    console.print("\n[bold cyan]Event Planning Crew - Input Required[/bold cyan]\n")

    event_details = {}

    # Event Topic
    while True:
        event_details['event_topic'] = Prompt.ask("📌 Event Topic").strip()
        if event_details['event_topic']:
            break
        console.print("[yellow]⚠️  Event topic cannot be empty. Please try again.[/yellow]")

    # Event Description
    while True:
        event_details['event_description'] = Prompt.ask("📝 Event Description").strip()
        if event_details['event_description']:
            break
        console.print("[yellow]⚠️  Event description cannot be empty. Please try again.[/yellow]")

    # Event City
    while True:
        event_details['event_city'] = Prompt.ask("📍 Event City (e.g., 'Lewis Center OH')").strip()
        if event_details['event_city']:
            break
        console.print("[yellow]⚠️  Event city cannot be empty. Please try again.[/yellow]")

    # Event Date or Date Range
    console.print("\n[cyan]Date Options:[/cyan]")
    console.print("  1. Single date (one specific day)")
    console.print("  2. Date range (flexible window)")

    mode_choice = Prompt.ask("\n📅 Do you have a single date or a date range?", choices=["1", "2"], default="1")

    if mode_choice == "2":
        event_details['event_date_mode'] = 'range'
        while True:
            start_input = Prompt.ask("📅 Start Date (YYYY-MM-DD)").strip()
            end_input = Prompt.ask("📅 End Date (YYYY-MM-DD)").strip()
            try:
                start_dt = datetime.strptime(start_input, '%Y-%m-%d')
                end_dt = datetime.strptime(end_input, '%Y-%m-%d')
                if start_dt > end_dt:
                    console.print("[yellow]⚠️  Start date must be on or before end date.[/yellow]")
                    continue
                event_details['event_start_date'] = start_input
                event_details['event_end_date'] = end_input
                # For compatibility, use start date as tentative_date
                event_details['tentative_date'] = start_input
                event_details['event_date_display'] = f"between {start_input} and {end_input}"
                break
            except ValueError:
                console.print("[yellow]⚠️  Invalid date format. Please use YYYY-MM-DD (e.g., 2025-09-20)[/yellow]")
    else:
        event_details['event_date_mode'] = 'single'
        while True:
            date_input = Prompt.ask("📅 Event Date (YYYY-MM-DD)").strip()
            try:
                # Validate date format
                datetime.strptime(date_input, '%Y-%m-%d')
                event_details['tentative_date'] = date_input
                event_details['event_date_display'] = date_input
                break
            except ValueError:
                console.print("[yellow]⚠️  Invalid date format. Please use YYYY-MM-DD (e.g., 2025-09-20)[/yellow]")

    # Expected Participants
    while True:
        try:
            participants = IntPrompt.ask("👥 Expected Participants")
            if participants > 0:
                event_details['expected_participants'] = participants
                break
            else:
                console.print("[yellow]⚠️  Participants must be greater than 0.[/yellow]")
        except ValueError:
            console.print("[yellow]⚠️  Please enter a valid number.[/yellow]")

    # Budget
    while True:
        try:
            budget = IntPrompt.ask("💰 Budget (in USD)")
            if budget > 0:
                event_details['budget'] = budget
                break
            else:
                console.print("[yellow]⚠️  Budget must be greater than 0.[/yellow]")
        except ValueError:
            console.print("[yellow]⚠️  Please enter a valid number.[/yellow]")

    # Venue Type
    venue_types = [
        "Conference Hall",
        "Hotel Ballroom",
        "Convention Center",
        "Outdoor Venue",
        "Corporate Office",
        "Other"
    ]
    console.print("\n[cyan]Venue Types:[/cyan]")
    for idx, vtype in enumerate(venue_types, 1):
        console.print(f"  {idx}. {vtype}")

    while True:
        choice = Prompt.ask(
            "\n🏛️  Select Venue Type",
            choices=[str(i) for i in range(1, len(venue_types) + 1)]
        )
        event_details['venue_type'] = venue_types[int(choice) - 1]

        if event_details['venue_type'] == "Other":
            custom_venue = Prompt.ask("   Enter custom venue type").strip()
            if custom_venue:
                event_details['venue_type'] = custom_venue
                break
        else:
            break

    # Output format selection
    console.print("\n[cyan]Select output formats (space-separated numbers):[/cyan]")
    console.print("  1. Markdown (.md)")
    console.print("  2. Word Document (.docx)")
    console.print("  3. PDF (.pdf)")
    console.print("  4. All formats")

    format_choice = Prompt.ask("\n📄 Output formats", default="4").strip()

    if format_choice == "4":
        event_details['output_formats'] = ['md', 'docx', 'pdf']
    else:
        format_map = {'1': 'md', '2': 'docx', '3': 'pdf'}
        selected = [format_map.get(c.strip()) for c in format_choice.split() if c.strip() in format_map]
        event_details['output_formats'] = selected if selected else ['md']

    # Confirmation
    console.print("\n[bold green]✓ Event Details Summary:[/bold green]")
    console.print(Panel.fit(
        f"""[cyan]Topic:[/cyan] {event_details['event_topic']}
[cyan]Description:[/cyan] {event_details['event_description']}
[cyan]City:[/cyan] {event_details['event_city']}
[cyan]Date:[/cyan] {event_details.get('event_date_display', event_details.get('tentative_date'))}
[cyan]Participants:[/cyan] {event_details['expected_participants']}
[cyan]Budget:[/cyan] ${event_details['budget']:,}
[cyan]Venue Type:[/cyan] {event_details['venue_type']}
[cyan]Output Formats:[/cyan] {', '.join(event_details['output_formats']).upper()}""",
        title="Review Your Input",
        border_style="green"
    ))

    if not Confirm.ask("\nProceed with these details?", default=True):
        console.print("[yellow]Restarting input...[/yellow]\n")
        return get_user_input()

    logger.info(f"User input collected for event: {event_details['event_topic']}")
    return event_details


def validate_event_details(event_details: Dict[str, Any]) -> None:
    """
    Validate required event details.

    Args:
        event_details: Dictionary containing event information

    Raises:
        ValueError: If required fields are missing or invalid
    """
    required_fields = [
        'event_topic', 'event_description', 'event_city',
        'tentative_date', 'expected_participants', 'budget', 'venue_type'
    ]

    missing_fields = [field for field in required_fields if field not in event_details]
    if missing_fields:
        raise ValueError(f"Missing required fields: {', '.join(missing_fields)}")

    # Validate numeric fields
    if event_details['expected_participants'] <= 0:
        raise ValueError("Expected participants must be greater than 0")
    if event_details['budget'] <= 0:
        raise ValueError("Budget must be greater than 0")

    logger.info("Event details validation passed")


def initialize_crew(mode: str = "basic") -> tuple[Crew, Agents, EventPlanner]:
    """Initialize and return the event planning crew with agents and tasks.

    Args:
        mode: Logical crew configuration key. Supported values:
            - "basic" (default): venue + logistics only
            - "full": venue + logistics + marketing + vendor outreach

    Returns:
        Tuple containing the crew, agents instance, and tasks instance
    """
    normalized_mode = (mode or "basic").strip().lower()
    logger.info("Initializing Event Planning Crew with mode=%s", normalized_mode)

    # Initialize agents and tasks
    agents = Agents()
    tasks = EventPlanner()

    # Core agents/tasks
    venue_coordinator = agents.venue_cordinator_agent()
    logistic_manager = agents.logistic_manager_agent()
    venue = tasks.venue_task
    logistics = tasks.logistics_task

    if normalized_mode in {"full", "event_full", "extended"}:
        # Include additional agents/tasks for marketing and vendor outreach
        marketing_agent = agents.marketing_communication_agent()
        vendor_agent = agents.vendor_outreach_coordinator_agent()
        marketing = tasks.marketing_task
        vendor_outreach = tasks.vendor_outreach_task

        crew = Crew(
            agents=[venue_coordinator, logistic_manager, marketing_agent, vendor_agent],
            tasks=[venue, logistics, marketing, vendor_outreach],
            verbose=True,
            memory=True,
        )
        logger.info(
            "Event Planning Crew initialized in FULL mode (Venue + Logistics + Marketing + Vendors)"
        )
    else:
        # Default/basic configuration: venue + logistics only
        crew = Crew(
            agents=[venue_coordinator, logistic_manager],
            tasks=[venue, logistics],
            verbose=True,
            memory=True,
        )
        logger.info(
            "Event Planning Crew initialized in BASIC mode (Venue + Logistics)"
        )

    return crew, agents, tasks


def run_event_crew(crew: Crew, event_details: Dict[str, Any], output_format: str = 'html') -> str:
    """
    Execute the event planning crew workflow.

    Args:
        crew: The configured Crew instance
        event_details: Dictionary containing event information
        output_format: Output format - 'html' or 'markdown' (default: 'html')

    Returns:
        Generated event plan as string in specified format

    Raises:
        Exception: If crew execution fails
    """
    logger.info(f"Starting event planning for: '{event_details.get('event_topic', 'Unknown')}'")

    try:
        validate_event_details(event_details)
        result = crew.kickoff(inputs=event_details)
        logger.info("Event planning crew execution completed successfully")

        markdown_result = str(result) if not isinstance(result, str) else result

        # Convert to HTML if requested
        if output_format.lower() == 'html':
            html_result = markdown_to_html(markdown_result)
            logger.info("Converted markdown output to HTML")
            return html_result

        return markdown_result

    except Exception as e:
        logger.error(f"Event planning crew execution failed: {e}", exc_info=True)
        raise


def load_venue_details(file_path: str = 'venue_details.json') -> Optional[Dict[str, Any]]:
    """
    Load venue details from JSON file.

    Args:
        file_path: Path to the venue details JSON file

    Returns:
        Venue details dictionary or None if file doesn't exist
    """
    if not os.path.exists(file_path):
        logger.warning(f"Venue details file not found: {file_path}")
        return None

    try:
        with open(file_path, 'r') as f:
            venue_data = json.load(f)
        logger.info(f"Venue details loaded from {file_path}")
        return venue_data
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse venue details JSON: {e}")
        return None
    except Exception as e:
        logger.error(f"Failed to load venue details: {e}")
        return None


def _format_venue_details(venue_data: Dict[str, Any]) -> str:
    """
    Format venue details as a readable string.

    Args:
        venue_data: Venue details dictionary

    Returns:
        Formatted string with venue information
    """
    lines = []
    for key, value in venue_data.items():
        formatted_key = key.replace('_', ' ').title()
        lines.append(f"[cyan]{formatted_key}:[/cyan] {value}")
    return "\n".join(lines)


def save_results(result_str: str, output_file: str) -> None:
    """
    Save event planning results to a markdown file.

    Args:
        result_str: The event planning result as string
        output_file: Path to the output markdown file

    Raises:
        IOError: If file cannot be written
    """
    try:
        # Ensure the directory exists
        os.makedirs(os.path.dirname(output_file), exist_ok=True)

        # Write the result to file
        with open(output_file, 'w', encoding='utf-8') as f:
            f.write(result_str)

        logger.info(f"Results saved to {output_file}")
    except Exception as e:
        logger.error(f"Failed to save results to {output_file}: {e}")
        raise


def display_results(result_str: str, venue_data: Optional[Dict[str, Any]],
                   generated_files: Dict[str, str]) -> None:
    """
    Display formatted results in the console.

    Args:
        result_str: The event planning result as string
        venue_data: Venue details dictionary (optional)
        generated_files: Dictionary of format to file path
    """
    console = Console()

    console.print("\n" + "=" * 80)
    console.print("[bold green]EVENT PLANNING RESULTS[/bold green]".center(80))
    console.print("=" * 80 + "\n")

    # Display venue details first if available
    if venue_data:
        console.print(Panel(
            _format_venue_details(venue_data),
            title="📍 Venue Details",
            border_style="cyan",
            padding=(1, 2)
        ))
        console.print()

    # Display main result as Markdown
    console.print(Panel(
        Markdown(result_str),
        title="📋 Complete Event Plan",
        border_style="green",
        padding=(1, 2)
    ))

    # Show generated files
    console.print("\n[bold cyan]📁 Generated Files:[/bold cyan]")
    for fmt, path in generated_files.items():
        console.print(f"  • {fmt.upper()}: [dim]{path}[/dim]")
    console.print()


def main() -> None:
    """Main execution function for event planning crew."""
    console = Console()

    try:
        logger.info("=" * 60)
        logger.info("EVENT PLANNING CREW - STARTING")
        logger.info("=" * 60)

        # Get event details from user
        event_details = get_user_input()

        # Initialize crew
        crew, agents, tasks = initialize_crew()

        # Run crew workflow
        result_str = run_event_crew(crew, event_details)

        # Load venue details
        venue_data = load_venue_details('venue_details.json')

        # Generate documents in requested formats
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        base_filename = f"event_plan_{timestamp}"

        console.print("\n[cyan]📝 Generating documents...[/cyan]")
        generated_files = generate_documents(
            content=result_str,
            base_filename=base_filename,
            formats=event_details.get('output_formats', ['md']),
            venue_data=venue_data
        )

        # Display results
        display_results(result_str, venue_data, generated_files)

        logger.info("=" * 60)
        logger.info("EVENT PLANNING CREW - COMPLETED")
        logger.info("=" * 60)

    except KeyboardInterrupt:
        console.print("\n[yellow]⚠️  Operation cancelled by user.[/yellow]")
        logger.info("Operation cancelled by user")
    except Exception as e:
        console.print(f"\n[bold red]❌ Error:[/bold red] {str(e)}")
        logger.error(f"Main execution failed: {e}", exc_info=True)
        raise


if __name__ == "__main__":
    main()
