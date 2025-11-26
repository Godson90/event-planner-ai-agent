"""Custom Search Tool wrapper to fix SerperDevTool argument issues."""
import os
from typing import Any, Optional, Type
from pydantic import BaseModel, Field
from crewai.tools import BaseTool


class SearchInput(BaseModel):
    """Input schema for search tool."""
    search_query: str = Field(default="", description="The search query to use for searching the internet")


class CustomSerperTool(BaseTool):
    """Custom wrapper for SerperDevTool that handles argument passing correctly."""

    name: str = "search_internet"
    description: str = "Search the internet for information using a search query"
    args_schema: Type[BaseModel] = SearchInput

    def __init__(self, **kwargs):
        """Initialize the custom search tool."""
        super().__init__(**kwargs)
        # Import here to avoid circular dependencies
        from crewai_tools import SerperDevTool
        try:
            self._serper_tool = SerperDevTool()
        except Exception as e:
            print(f"Warning: Could not initialize SerperDevTool: {e}")
            self._serper_tool = None

    def _run(self, search_query: str = "", **kwargs: Any) -> str:
        """
        Execute search using SerperDevTool.

        Args:
            search_query: The query to search for
            **kwargs: Additional arguments (may contain description, metadata, type, etc.)

        Returns:
            Search results as a string
        """
        if not self._serper_tool:
            return "Search tool is not available. Please set SERPER_API_KEY in your .env file."

        try:
            # Handle cases where search_query might be empty or in kwargs
            if not search_query and 'search_query' in kwargs:
                search_query = kwargs.pop('search_query')

            # If still no search query, try to get from description
            if not search_query and 'description' in kwargs:
                search_query = kwargs.pop('description')

            if not search_query:
                return "Error: No search query provided"

            # Clean kwargs to remove ALL CrewAI metadata
            clean_kwargs = {k: v for k, v in kwargs.items()
                           if k not in ['description', 'metadata', 'name', 'type', 'input_type', 'input_value']}

            # Call the underlying SerperDevTool with just the search query
            result = self._serper_tool._run(search_query)
            return str(result)
        except Exception as e:
            return f"Search failed: {str(e)}"
