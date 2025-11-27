/**
 * Event Planner AI - ChatGPT-Style Frontend
 * Conversational interface for event planning
 */

// ===== State Management =====
const ConversationSteps = {
    WELCOME: 'welcome',
    EVENT_TOPIC: 'event_topic',
    EVENT_DESCRIPTION: 'event_description',
    EVENT_CITY: 'event_city',
    TENTATIVE_DATE: 'tentative_date',
    EXPECTED_PARTICIPANTS: 'expected_participants',
    BUDGET: 'budget',
    VENUE_TYPE: 'venue_type',
    CONFIRMATION: 'confirmation',
    PROCESSING: 'processing',
    RESULTS: 'results'
};

let state = {
    currentStep: ConversationSteps.WELCOME,
    eventData: {},
    taskId: null,
    statusCheckInterval: null
};

// ===== DOM Elements =====
const chatMessages = document.getElementById('chat-messages');
const chatInput = document.getElementById('chat-input');
const sendBtn = document.getElementById('send-btn');
const newChatBtn = document.getElementById('new-chat-btn');
const logoutBtn = document.getElementById('logout-btn');
const historyList = document.getElementById('history-list');
const historyEmpty = document.getElementById('history-empty');

// ===== Initialization =====
document.addEventListener('DOMContentLoaded', () => {
    initializeChat();
    setupEventListeners();
    loadHistory();
});

function initializeChat() {
    startConversation();
}

function setupEventListeners() {
    // Send message on button click
    sendBtn.addEventListener('click', handleSend);

    // Send message on Enter (Shift+Enter for new line)
    chatInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            handleSend();
        }
    });

    // Enable/disable send button based on input
    chatInput.addEventListener('input', () => {
        sendBtn.disabled = !chatInput.value.trim();
        autoResizeTextarea();
    });

    // New chat button
    newChatBtn.addEventListener('click', resetConversation);

    // Logout button
    logoutBtn.addEventListener('click', handleLogout);
}

function autoResizeTextarea() {
    chatInput.style.height = 'auto';
    chatInput.style.height = Math.min(chatInput.scrollHeight, 200) + 'px';
}

// ===== Conversation Flow =====
function startConversation() {
    state.currentStep = ConversationSteps.EVENT_TOPIC;
    addAIMessage("Hi! I'm your Event Planner AI assistant. I'll help you plan your perfect event. Let's get started!\n\nWhat's your event topic or name?");
}

function handleSend() {
    const userInput = chatInput.value.trim();
    if (!userInput) return;

    // Add user message
    addUserMessage(userInput);
    chatInput.value = '';
    sendBtn.disabled = true;
    chatInput.style.height = 'auto';

    // Process input based on current step
    processUserInput(userInput);
}

async function processUserInput(input) {
    showTypingIndicator();

    await delay(800); // Simulate AI thinking

    removeTypingIndicator();

    switch (state.currentStep) {
        case ConversationSteps.EVENT_TOPIC:
            state.eventData.event_topic = input;
            state.currentStep = ConversationSteps.EVENT_DESCRIPTION;
            addAIMessage(`Great! "${input}" sounds interesting. Tell me more about this event. What's the description?`);
            break;

        case ConversationSteps.EVENT_DESCRIPTION:
            state.eventData.event_description = input;
            state.currentStep = ConversationSteps.EVENT_CITY;
            addAIMessage("Perfect! Where will this event take place? Please provide the city and state (e.g., 'New York, NY').");
            break;

        case ConversationSteps.EVENT_CITY:
            state.eventData.event_city = input;
            state.currentStep = ConversationSteps.TENTATIVE_DATE;
            addAIMessage(
                "Got it! When are you planning to host this event? You can enter " +
                "either a single date (YYYY-MM-DD) or a date range like '2025-09-20 to 2025-09-22'."
            );
            break;

        case ConversationSteps.TENTATIVE_DATE: {
            const trimmed = input.trim();
            const rangeMatch = trimmed.split(/\s+to\s+/i);

            if (rangeMatch.length === 2) {
                const start = rangeMatch[0].trim();
                const end = rangeMatch[1].trim();
                if (!isValidDate(start) || !isValidDate(end)) {
                    addAIMessage(
                        "For a range, please use 'YYYY-MM-DD to YYYY-MM-DD' (e.g., 2025-09-20 to 2025-09-22)."
                    );
                    return;
                }
                const startDate = new Date(start);
                const endDate = new Date(end);
                if (startDate > endDate) {
                    addAIMessage("The start date must be on or before the end date.");
                    return;
                }
                state.eventData.event_date_mode = 'range';
                state.eventData.event_start_date = start;
                state.eventData.event_end_date = end;
                state.eventData.tentative_date = start;
            } else {
                if (!isValidDate(trimmed)) {
                    addAIMessage("That doesn't look like a valid date. Please use the format YYYY-MM-DD (e.g., 2025-06-15).");
                    return;
                }
                state.eventData.event_date_mode = 'single';
                state.eventData.tentative_date = trimmed;
            }

            state.currentStep = ConversationSteps.EXPECTED_PARTICIPANTS;
            addAIMessage("Excellent! How many people are you expecting to attend?");
            break;
        }

        case ConversationSteps.EXPECTED_PARTICIPANTS:
            const participants = parseInt(input);
            if (isNaN(participants) || participants <= 0) {
                addAIMessage("Please enter a valid number of participants (must be greater than 0).");
                return;
            }
            state.eventData.expected_participants = participants;
            state.currentStep = ConversationSteps.BUDGET;
            addAIMessage("Great! What's your budget for this event in USD?");
            break;

        case ConversationSteps.BUDGET:
            const budget = parseInt(input.replace(/[,$]/g, ''));
            if (isNaN(budget) || budget <= 0) {
                addAIMessage("Please enter a valid budget amount (must be greater than 0).");
                return;
            }
            state.eventData.budget = budget;
            state.currentStep = ConversationSteps.VENUE_TYPE;
            addAIMessage("Perfect! Finally, what type of venue are you looking for?");
            showVenueTypeOptions();
            break;

        case ConversationSteps.VENUE_TYPE:
            state.eventData.venue_type = input;
            state.currentStep = ConversationSteps.CONFIRMATION;
            showConfirmationSummary();
            break;
    }
}

// ===== Venue Type Selection =====
function showVenueTypeOptions() {
    const venueTypes = [
        'Conference Hall',
        'Hotel Ballroom',
        'Convention Center',
        'Outdoor Venue',
        'Corporate Office',
        'Other'
    ];

    const quickActionsHTML = `
        <div class="quick-actions">
            ${venueTypes.map(type =>
                `<button class="quick-action-btn" onclick="selectVenueType('${type}')">${type}</button>`
            ).join('')}
        </div>
    `;

    const lastMessage = chatMessages.lastElementChild;
    const messageContent = lastMessage.querySelector('.message-content');
    messageContent.innerHTML += quickActionsHTML;
}

function selectVenueType(type) {
    if (type === 'Other') {
        const customType = prompt("Please enter your custom venue type:");
        if (customType && customType.trim()) {
            state.eventData.venue_type = customType.trim();
        } else {
            return;
        }
    } else {
        state.eventData.venue_type = type;
    }

    addUserMessage(state.eventData.venue_type);
    state.currentStep = ConversationSteps.CONFIRMATION;

    showTypingIndicator();
    setTimeout(() => {
        removeTypingIndicator();
        showConfirmationSummary();
    }, 800);
}

// ===== Confirmation Summary =====
function showConfirmationSummary() {
    const summaryHTML = `
        <div class="summary-card">
            <h3>📋 Event Summary</h3>
            <div class="summary-item">
                <span class="summary-label">Event Topic:</span>
                <span class="summary-value">${state.eventData.event_topic}</span>
            </div>
            <div class="summary-item">
                <span class="summary-label">Description:</span>
                <span class="summary-value">${state.eventData.event_description}</span>
            </div>
            <div class="summary-item">
                <span class="summary-label">City:</span>
                <span class="summary-value">${state.eventData.event_city}</span>
            </div>
            <div class="summary-item">
                <span class="summary-label">Date:</span>
                <span class="summary-value">${state.eventData.event_start_date && state.eventData.event_end_date
                    ? `between ${state.eventData.event_start_date} and ${state.eventData.event_end_date}`
                    : state.eventData.tentative_date}
                </span>
            </div>
            <div class="summary-item">
                <span class="summary-label">Participants:</span>
                <span class="summary-value">${state.eventData.expected_participants}</span>
            </div>
            <div class="summary-item">
                <span class="summary-label">Budget:</span>
                <span class="summary-value">$${state.eventData.budget.toLocaleString()}</span>
            </div>
            <div class="summary-item">
                <span class="summary-label">Venue Type:</span>
                <span class="summary-value">${state.eventData.venue_type}</span>
            </div>
            <div class="summary-actions">
                <button class="btn btn-primary" onclick="confirmAndPlan()">✓ Confirm & Plan Event</button>
                <button class="btn btn-secondary" onclick="resetConversation()">✎ Start Over</button>
            </div>
        </div>
    `;

    addAIMessage("Perfect! Here's a summary of your event. Please review and confirm:", summaryHTML);
}

// ===== API Calls =====
async function confirmAndPlan() {
    state.currentStep = ConversationSteps.PROCESSING;
    addAIMessage("Excellent! Let me start planning your event. This will take a few moments...");

    showTypingIndicator();

    try {
        // Submit event for planning
        const response = await fetch('/api/plan-event', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(state.eventData)
        });

        if (!response.ok) {
            throw new Error('Failed to start event planning');
        }

        const data = await response.json();
        state.taskId = data.task_id;

        // Start polling for status
        removeTypingIndicator();
        addAIMessage("🚀 AI agents are working on your event plan...");
        startStatusPolling();

    } catch (error) {
        removeTypingIndicator();
        addAIMessage(`❌ Sorry, something went wrong: ${error.message}. Please try again.`);
        state.currentStep = ConversationSteps.CONFIRMATION;
    }
}

function startStatusPolling() {
    state.statusCheckInterval = setInterval(async () => {
        try {
            const response = await fetch(`/api/status/${state.taskId}`);
            const data = await response.json();

            if (data.status === 'completed') {
                clearInterval(state.statusCheckInterval);
                displayResults(data);
            } else if (data.status === 'failed') {
                clearInterval(state.statusCheckInterval);
                addAIMessage(`❌ Event planning failed: ${data.error}`);
            } else {
                // Update progress message if available
                if (data.message) {
                    updateLastAIMessage(`🔄 ${data.message}`);
                }
            }
        } catch (error) {
            clearInterval(state.statusCheckInterval);
            addAIMessage(`❌ Error checking status: ${error.message}`);
        }
    }, 2000);
}

function displayResults(data) {
    state.currentStep = ConversationSteps.RESULTS;

    addAIMessage("✅ Your event plan is ready!");

    // Display venue details if available
    if (data.venue_data) {
        const venueHTML = formatVenueCard(data.venue_data);
        addResultCard("📍 Venue Details", venueHTML);
    }

    // Display event plan (HTML content)
    addResultCard("📋 Complete Event Plan", data.result);

    // Add download options
    const downloadHTML = `
        <div class="download-buttons">
            <button onclick="handleDownload('md')">📥 Download Markdown</button>
            <button onclick="handleDownload('docx')">📥 Download Word</button>
            <button onclick="handleDownload('pdf')">📥 Download PDF</button>
        </div>
    `;
    addResultCard("💾 Download Options", downloadHTML);

    // Save to history
    saveToHistory();
    loadHistory();
}

function formatVenueCard(venueData) {
    let html = '<div style="display: grid; gap: 12px;">';
    for (const [key, value] of Object.entries(venueData)) {
        const label = key.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
        html += `
            <div style="display: flex; justify-content: space-between; padding: 8px; background: white; border-radius: 6px; border-left: 3px solid #10a37f;">
                <strong style="color: #6e6e80;">${label}:</strong>
                <span>${value}</span>
            </div>
        `;
    }
    html += '</div>';
    return html;
}

// ===== Message Rendering =====
function addUserMessage(content) {
    const messageDiv = document.createElement('div');
    messageDiv.className = 'message user';
    messageDiv.innerHTML = `
        <div class="message-avatar">👤</div>
        <div class="message-content">${escapeHtml(content)}</div>
    `;
    chatMessages.appendChild(messageDiv);
    scrollToBottom();
}

function addAIMessage(content, htmlContent = '') {
    const messageDiv = document.createElement('div');
    messageDiv.className = 'message ai';

    const displayContent = htmlContent || escapeHtml(content).replace(/\n/g, '<br>');

    messageDiv.innerHTML = `
        <div class="message-avatar">🤖</div>
        <div class="message-content">${displayContent}</div>
    `;
    chatMessages.appendChild(messageDiv);
    scrollToBottom();
}

function addResultCard(title, htmlContent) {
    const cardDiv = document.createElement('div');
    cardDiv.className = 'message ai';
    cardDiv.innerHTML = `
        <div class="message-avatar">🤖</div>
        <div class="message-content" style="max-width: 85%;">
            <div class="result-card">
                <h3>${title}</h3>
                <div>${htmlContent}</div>
            </div>
        </div>
    `;
    chatMessages.appendChild(cardDiv);
    scrollToBottom();
}

function showTypingIndicator() {
    const typingDiv = document.createElement('div');
    typingDiv.className = 'message ai';
    typingDiv.id = 'typing-indicator';
    typingDiv.innerHTML = `
        <div class="message-avatar">🤖</div>
        <div class="message-content">
            <div class="typing-indicator">
                <div class="typing-dot"></div>
                <div class="typing-dot"></div>
                <div class="typing-dot"></div>
            </div>
        </div>
    `;
    chatMessages.appendChild(typingDiv);
    scrollToBottom();
}

function removeTypingIndicator() {
    const typing = document.getElementById('typing-indicator');
    if (typing) {
        typing.remove();
    }
}

function updateLastAIMessage(content) {
    const messages = chatMessages.querySelectorAll('.message.ai');
    if (messages.length > 0) {
        const lastMessage = messages[messages.length - 1];
        const contentDiv = lastMessage.querySelector('.message-content');
        if (contentDiv && !contentDiv.querySelector('.result-card, .summary-card')) {
            contentDiv.textContent = content;
        }
    }
}

function scrollToBottom() {
    setTimeout(() => {
        chatMessages.scrollTop = chatMessages.scrollHeight;
    }, 100);
}

// ===== History Management =====
function loadHistory() {
    fetch('/api/history')
        .then(res => res.json())
        .then(data => {
            if (data.events && data.events.length > 0) {
                historyList.innerHTML = data.events.map(event => `
                    <div class="history-item" onclick="loadHistoryEvent('${event.task_id}')">
                        ${event.event_topic} - ${event.created_at}
                    </div>
                `).join('');
                historyEmpty.style.display = 'none';
            } else {
                historyEmpty.style.display = 'block';
            }
        })
        .catch(err => console.error('Failed to load history:', err));
}

function loadHistoryEvent(taskId) {
    fetch(`/api/event/${taskId}`)
        .then(res => res.json())
        .then(data => {
            resetConversation();
            addAIMessage("Here's your previously planned event:");

            if (data.venue_data) {
                const venueHTML = formatVenueCard(data.venue_data);
                addResultCard("📍 Venue Details", venueHTML);
            }

            addResultCard("📋 Event Plan", data.result);

            const downloadHTML = `
                <div class="download-buttons">
                    <button onclick="handleDownload('md', '${taskId}')">📥 Markdown</button>
                    <button onclick="handleDownload('docx', '${taskId}')">📥 Word</button>
                    <button onclick="handleDownload('pdf', '${taskId}')">📥 PDF</button>
                </div>
            `;
            addResultCard("💾 Download Options", downloadHTML);
        })
        .catch(err => {
            addAIMessage("Sorry, couldn't load that event. It may have expired.");
        });
}

function saveToHistory() {
    // History is automatically saved on the backend
}

// ===== Downloads =====
function handleDownload(format, taskId = null) {
    const id = taskId || state.taskId;
    if (!id) return;

    const url = `/api/download/${id}/${format}`;
    window.open(url, '_blank');
}

// ===== Utility Functions =====
function resetConversation() {
    chatMessages.innerHTML = '';
    state = {
        currentStep: ConversationSteps.WELCOME,
        eventData: {},
        taskId: null,
        statusCheckInterval: null
    };
    if (state.statusCheckInterval) {
        clearInterval(state.statusCheckInterval);
    }
    startConversation();
}

function handleLogout() {
    if (confirm('Are you sure you want to logout?')) {
        window.location.href = '/logout';
    }
}

function isValidDate(dateString) {
    const regex = /^\d{4}-\d{2}-\d{2}$/;
    if (!regex.test(dateString)) return false;

    const date = new Date(dateString);
    return date instanceof Date && !isNaN(date);
}

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

function delay(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
}
