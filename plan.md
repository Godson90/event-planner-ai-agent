# Real-Time Event Intelligence Plan

## PLAN
1. Add domain-specific real-time sources (venues, weather, demand, travel, calendars).
2. Use MCP only as the integration layer; keep authoritative APIs as source of truth.
3. Add confidence scoring by cross-checking at least 2 sources for critical data (price, availability, schedule).

## CODE
N/A

## Top MCP/tools to improve real-time accuracy

### Venue + local vendor intelligence
- Google Places API for place details/search/hours/contact and Routes API for travel time/matrix.
- Add Mapbox MCP Server if you want MCP-native geospatial tools (routing/matrix/POI) quickly.

### Event demand + competitor signal
- Ticketmaster Discovery API to detect overlapping events, venue congestion windows, and demand spikes.

### Weather + risk operations
- NOAA/NWS API for US forecasts + alerts (free/public), then feed into risk/contingency stage.

### Travel and accommodation realism
- Amadeus APIs for flights/hotels/transfers; use production endpoints for real-time (test is limited/cached).

### Calendar and meeting operations
- Google Calendar API + Google Workspace Events (Meet/Workspace event subscriptions).
- Microsoft Graph calendar/events for Outlook/Teams orgs.

### Communications execution
- Slack MCP server for operational workflows (post updates, reminders, escalation threads).

### MCP ecosystem management
- Use MCP Registry + official `modelcontextprotocol/servers` as your baseline for vetted server patterns.

## High-confidence stack for your app right now
1. Google Places + Routes
2. NOAA/NWS
3. Ticketmaster Discovery
4. Amadeus (production)
5. Calendar connectors (Google + Microsoft)
6. Slack MCP for execution loop

## SECURITY REVIEW

### Main risks
1. API key leakage across MCP servers/tools.
2. Untrusted community MCP servers with broad scopes.
3. Hallucination risk when one source is stale or fails.

### Mitigations
1. Use least-privilege credentials per tool and rotate keys.
2. Prefer official/vendor-maintained MCP servers first.
3. Enforce "critical fields require 2-source confirmation" before final recommendations.
4. Log source URL + retrieval timestamp for every price/availability claim.

## Sources
1. Google Places API
2. Google Routes API: Compute Routes
3. Google Routes API: Route Matrix
4. Ticketmaster Discovery API
5. NOAA/NWS Web API
6. Amadeus test vs production data
7. Google Calendar API quickstart
8. Google Workspace Events API
9. Microsoft Graph calendar search/events
10. MCP specification
11. MCP official servers repo
12. MCP Registry
13. Mapbox MCP Server
14. Yelp Places API auth/docs
