import os
from crewai import Crew
from Agents import Agents
from Task import SupportTask
from rich.console import Console
from rich.markdown import Markdown

# Explicit import instead of wildcard
try:
    from Log import LOGGER
except ImportError:
    # Fallback if Log module doesn't exist
    import logging
    LOGGER = logging.getLogger(__name__)
    logging.basicConfig(level=logging.INFO)

# ---- API key check BEFORE initialization ----
if not os.getenv("OPENAI_API_KEY"):
    LOGGER.error("OPENAI_API_KEY is not set in the environment.")
    print("[ERROR] OPENAI_API_KEY environment variable is required. Please set it and try again.")
    exit(1)

agents = Agents()
tasks = SupportTask()

# ---- build agents once ----
support_rep = agents.support_agent()
quality_assurance = agents.support_quality_assurance_agent()

# ---- build tasks once ----
inquiry_task_rep = tasks.inquiry_task
quality_assurance_task = tasks.quality_assurance_task

# ---- assemble Crew ----
crew = Crew(
    agents=[support_rep, quality_assurance],
    tasks=[inquiry_task_rep, quality_assurance_task],
    verbose=False,
    memory=True,
)

if __name__ == "__main__":
    try:
        # Get and validate user inputs
        customer = input("Please enter customer ID: ").strip()
        if not customer:
            raise ValueError("Customer ID cannot be empty")
            
        person = input("Please enter your first name: ").strip()
        if not person:
            raise ValueError("First name cannot be empty")
            
        inquiry = input("How can I help you?: ").strip()
        if not inquiry:
            raise ValueError("Inquiry cannot be empty")

        # Execute crew
        result = crew.kickoff(inputs={
            "customer": customer,
            "person": person,
            "inquiry": inquiry
        })
        
        # Ensure printable string
        try:
            result_str = result if isinstance(result, str) else str(result)
        except Exception as format_error:
            LOGGER.warning(f"Failed to format result: {format_error}")
            result_str = "Result could not be formatted for display."
        
        # Pretty terminal preview
        Console().print(Markdown(result_str))
        
    except ValueError as ve:
        # Handle validation errors
        print(f"[ERROR] Invalid input: {ve}")
        LOGGER.error(f"Input validation failed: {ve}")
    except KeyboardInterrupt:
        print("\n[INFO] Operation cancelled by user.")
        LOGGER.info("Operation cancelled by user (KeyboardInterrupt)")
    except Exception as e:
        # Log once with full traceback
        LOGGER.exception(f"Unhandled exception occurred during crew execution")
        print(f"[ERROR] An error occurred: {e}")