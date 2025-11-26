from pydantic import BaseModel
from typing import List, Optional

# Define comprehensive Pydantic models for event planning output


class VenueDetails(BaseModel):
    name: str
    address: str
    city: str
    capacity: int
    venue_type: str
    availability: str
    estimated_cost: str
    facilities: List[str]
    accessibility: str
    parking: str
    contact_name: Optional[str] = None
    contact_phone: Optional[str] = None
    contact_email: Optional[str] = None
    booking_status: str
    recommendation_reason: str


class MarketingCampaign(BaseModel):
    campaign_overview: str
    channels: List[str]
    target_audience: str
    content_strategy: str
    promotional_budget: str
    expected_reach: str
    engagement_tactics: List[str]
    timeline: str
    success_metrics: List[str]


class LogisticsPartner(BaseModel):
    name: str
    website: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    services: str
    cost_estimate: str


class LogisticsPlan(BaseModel):
    catering_partner: LogisticsPartner
    equipment_rental_partner: LogisticsPartner
    setup_schedule: dict
    budget_breakdown: dict
    transportation_notes: Optional[str] = None
    technical_requirements: List[str]


class VendorOutreach(BaseModel):
    contact_strategy: str
    best_contact_time: str
    lead_time_needed: str
    key_preparation_items: List[str]
    email_template: str
    negotiation_tips: List[str]
    important_questions: List[str]


class EventPlan(BaseModel):
    event_title: str
    event_description: str
    event_date: str
    event_city: str
    expected_participants: int
    total_budget: str
    venue_details: VenueDetails
    marketing_campaign: MarketingCampaign
    logistics_plan: LogisticsPlan
    vendor_outreach: VendorOutreach
    executive_summary: str
    next_steps: List[str]