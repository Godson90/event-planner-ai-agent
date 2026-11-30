/**
 * Planora AI - ChatGPT-Style Frontend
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
    RESULTS: 'results',
    FOLLOW_UP: 'follow_up',
};

let state = {
    currentStep: ConversationSteps.WELCOME,
    eventData: {},
    taskId: null,
    statusCheckInterval: null,
    modelKey: 'basic',
    planningPreferences: {
        risk_tolerance: 'medium',
        quality_mode: 'high',
        style: 'detailed',
    },
    constraints: {
        accessibility: '',
        must_include: [],
        must_exclude: [],
    },
    csrfToken: null,
};

// ===== DOM Elements =====
const chatMessages = document.getElementById('chat-messages');
const chatInput = document.getElementById('chat-input');
const sendBtn = document.getElementById('send-btn');
const newChatBtn = document.getElementById('new-chat-btn');
const logoutBtn = document.getElementById('logout-btn');
const settingsBtn = document.getElementById('settings-btn');
const historyList = document.getElementById('history-list');
const historyEmpty = document.getElementById('history-empty');
const mobileMenuToggle = document.getElementById('mobile-menu-toggle');
const sidebar = document.getElementById('sidebar');

// ===== Initialization =====
document.addEventListener('DOMContentLoaded', () => {
    initializeChat();
    setupEventListeners();
    initModelSelector();
    loadHistory();
    loadProfile();
});

function initializeChat() {
    startConversation();
}

function initModelSelector() {
    const modelSelect = document.getElementById('model-select');
    if (!modelSelect) return;

    // Initialize from current value
    const initial = modelSelect.value || 'basic';
    state.modelKey = initial;

    modelSelect.addEventListener('change', () => {
        const value = modelSelect.value || 'basic';
        state.modelKey = value;
    });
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

    if (settingsBtn) {
        settingsBtn.addEventListener('click', () => {
            window.location.href = '/settings';
        });
    }

    // Mobile menu toggle
    mobileMenuToggle.addEventListener('click', toggleMobileMenu);

    // Close sidebar when clicking outside on mobile
    document.addEventListener('click', (e) => {
        if (window.innerWidth <= 768 &&
            sidebar.classList.contains('active') &&
            !sidebar.contains(e.target) &&
            !mobileMenuToggle.contains(e.target)) {
            closeMobileMenu();
        }
    });

    // Close sidebar when clicking history item on mobile
    historyList.addEventListener('click', (e) => {
        if (window.innerWidth <= 768 && e.target.closest('.history-content')) {
            closeMobileMenu();
        }
    });
}

function toggleMobileMenu() {
    sidebar.classList.toggle('active');
    mobileMenuToggle.classList.toggle('active');
}

function closeMobileMenu() {
    sidebar.classList.remove('active');
    mobileMenuToggle.classList.remove('active');
}

function autoResizeTextarea() {
    chatInput.style.height = 'auto';
    // Keep the input comfortable but let it grow before scrolling.
    chatInput.style.height = Math.min(chatInput.scrollHeight, 220) + 'px';
}

// ===== Conversation Flow =====
function startConversation() {
    state.currentStep = ConversationSteps.EVENT_TOPIC;
    addAIMessage("Hi! I'm your Planora AI assistant. I'll help you plan your perfect event. Let's get started!\n\nWhat's your event topic or name?");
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

    try {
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
            // Allow either single date or simple "start to end" range input.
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
                // For compatibility with backend/tasks
                state.eventData.tentative_date = start;
                state.eventData.event_date_display = `between ${start} and ${end}`;
            } else {
                if (!isValidDate(trimmed)) {
                    addAIMessage("That doesn't look like a valid date. Please use the format YYYY-MM-DD (e.g., 2025-06-15).");
                    return;
                }
                state.eventData.event_date_mode = 'single';
                state.eventData.tentative_date = trimmed;
                state.eventData.event_date_display = trimmed;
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

        case ConversationSteps.FOLLOW_UP:
            // Forward follow-up questions to the backend and render the answer
            // from the JSON response. SSE is still used for status/content
            // streaming during the initial planning run only.
            try {
                showTypingIndicator();
                const headers = await getJsonHeaders();
                const followUpMode = detectFollowUpMode(input);
                const response = await fetch(`/api/follow-up/${state.taskId}`, {
                    method: 'POST',
                    headers,
                    body: JSON.stringify({
                        question: input,
                        mode: followUpMode,
                    })
                });

                const data = await response.json().catch(() => null);
                removeTypingIndicator();

                if (!response.ok || !data || !data.success) {
                    const errorMsg = (data && data.error) || 'Failed to get follow-up answer.';
                    addAIMessage(`❌ ${errorMsg}`);
                    return;
                }

                const variants = Array.isArray(data.variants) ? data.variants : null;

                if (variants && variants.length > 0) {
                    // Render three ChatGPT-style options when the backend provides variants.
                    const groupHtmlParts = [];
                    groupHtmlParts.push('<div class="multi-variant-group">');
                    variants.forEach((variant) => {
                        const label = variant.label || variant.id || '';
                        const description = variant.description || '';
                        const vHtml = variant.answer_html || '';
                        const header = `
                            <div class="variant-header">
                                <div class="variant-label">${escapeHtml(label)}</div>
                                ${description ? `<div class="variant-description">${escapeHtml(description)}</div>` : ''}
                            </div>
                        `;
                        const body = vHtml || formatMarkdown(variant.answer_markdown || '');
                        groupHtmlParts.push(`
                            <div class="variant-card">
                                ${header}
                                <div class="variant-body">${body}</div>
                            </div>
                        `);
                    });
                    groupHtmlParts.push('</div>');

                    addAIMessage('', groupHtmlParts.join(''));
                } else {
                    // Backwards-compatible single-answer behaviour.
                    const answerHtml = data.answer_html || '';
                    const answerMarkdown = data.answer_markdown || '';

                    if (answerHtml) {
                        addAIMessage('', answerHtml);
                    } else if (answerMarkdown) {
                        addAIMessage(answerMarkdown);
                    } else {
                        addAIMessage('⚠️ Received an empty follow-up answer from the server.');
                    }
                }

                // Emit an explicit completion status line so tests can detect
                // that the follow-up pipeline has finished.
                const completionMessage = (data.message && String(data.message)) || 'Follow-up answer completed.';
                const grounding = typeof data.grounding_score === 'number'
                    ? ` (Grounding score: ${data.grounding_score.toFixed(1)}/100)`
                    : '';
                addAIMessage(`${completionMessage}${grounding}`);
            } catch (err) {
                removeTypingIndicator();
                addAIMessage(`❌ Sorry, I couldn't process that follow-up: ${err.message}`);
            }
            break;
    }
    } catch (err) {
        // Ensure the typing indicator is cleared and surface a helpful
        // error message instead of failing silently.
        removeTypingIndicator();
        console.error('Error in processUserInput:', err);
        addAIMessage(`⚠️ Sorry, something went wrong while processing that step: ${err && err.message ? err.message : err}`);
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
                <span class="summary-value">${state.eventData.event_date_display || state.eventData.tentative_date}</span>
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

    try {
        // Submit event for planning
        const payload = {
            ...state.eventData,
            model_key: state.modelKey || 'basic',
            planning_preferences: state.planningPreferences,
            constraints: state.constraints,
        };
        const headers = await getJsonHeaders();

        const response = await fetch('/api/plan-event', {
            method: 'POST',
            headers,
            body: JSON.stringify(payload)
        });

        let data = null;
        try {
            data = await response.json();
        } catch (_) {
            // ignore JSON parse errors, will fall back to generic message
        }

        if (!response.ok || !data || !data.success) {
            const message = (data && data.error) || 'Failed to start event planning.';
            addAIMessage(`❌ ${message}`);
            state.currentStep = ConversationSteps.CONFIRMATION;
            return;
        }

        state.taskId = data.task_id;

        // Start streaming updates
        startStreamingUpdates();

    } catch (error) {
        addAIMessage(`❌ Sorry, something went wrong: ${error.message}. Please try again.`);
        state.currentStep = ConversationSteps.CONFIRMATION;
    }
}

let currentStreamingMessageId = null;

function startStreamingUpdates() {
    const eventSource = new EventSource(`/api/stream/${state.taskId}`);

    eventSource.onmessage = (event) => {
        try {
            const message = JSON.parse(event.data);

            if (message.error) {
                eventSource.close();
                addAIMessage(`❌ Error: ${message.error}`);
                return;
            }

            if (message.type === 'error') {
                eventSource.close();
                currentStreamingMessageId = null;
                addAIMessage(`❌ Error: ${message.content}`);
                return;
            }

            // Handle different message types
            if (message.type === 'status') {
                // Status updates appear as separate messages
                addAIMessage(message.content);
            } else if (message.type === 'content') {
                // Content messages get appended to a single streaming message
                if (!currentStreamingMessageId) {
                    currentStreamingMessageId = addStreamingMessage('');
                }
                // Append content directly (HTML blocks or markdown)
                appendToStreamingMessage(currentStreamingMessageId, message.content);
            }

            if (message.type === 'complete') {
                eventSource.close();
                currentStreamingMessageId = null;
                showDownloadOptions();
                // Invite the user to continue the conversation with follow-ups
                addAIMessage(
                    "✅ Your event plan is ready. You can now ask follow-up questions about this plan, " +
                    "for example: 'Summarize the plan for executives', 'Expand the Risk & Contingency section', " +
                    "or 'Adjust the budget for 50 more guests.'"
                );
                state.currentStep = ConversationSteps.FOLLOW_UP;
                return;
            }
            if (message.type === 'needs_revision') {
                eventSource.close();
                currentStreamingMessageId = null;
                const score = typeof message.quality_score === 'number'
                    ? message.quality_score.toFixed(1)
                    : 'n/a';
                addAIMessage(
                    `⚠️ The plan is available but flagged for revision (quality score: ${score}/100). ` +
                    'Review the result and run a budget or risk follow-up to refine it.'
                );
                showDownloadOptions();
                state.currentStep = ConversationSteps.FOLLOW_UP;
                return;
            }
        } catch (error) {
            console.error('Error parsing stream message:', error);
        }
    };

    eventSource.onerror = (error) => {
        console.error('EventSource error:', error);
        eventSource.close();

        // Fallback to polling if streaming fails
        if (state.currentStep === ConversationSteps.PROCESSING) {
            addAIMessage('⚠️ Streaming failed, falling back to status updates...');
            startStatusPolling();
        }
    };

    // Store reference for cleanup
    state.eventSource = eventSource;
}

function startStatusPolling() {
    state.statusCheckInterval = setInterval(async () => {
        try {
            const response = await fetch(`/api/status/${state.taskId}`);
            const data = await response.json();

            if (data.status === 'completed') {
                clearInterval(state.statusCheckInterval);
                displayResults(data);
            } else if (data.status === 'needs_revision') {
                clearInterval(state.statusCheckInterval);
                displayResults(data);
                const score = typeof data.quality_score === 'number'
                    ? data.quality_score.toFixed(1)
                    : 'n/a';
                addAIMessage(`⚠️ Plan needs revision (quality score: ${score}/100).`);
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

    // Add download options (Word only)
    const downloadHTML = `
        <div class="download-buttons">
            <button onclick="handleDownload('docx')">📥 Download Word</button>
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
        const rawLabel = key.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
        const safeLabel = escapeHtml(String(rawLabel));
        const safeValue = escapeHtml(String(value));
        html += `
            <div style="display: flex; justify-content: space-between; padding: 8px; background: white; border-radius: 6px; border-left: 3px solid #10a37f;">
                <strong style="color: #6e6e80;">${safeLabel}:</strong>
                <span>${safeValue}</span>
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

function formatContent(text) {
    if (!text) return '';

    // Check if content is already HTML (from backend)
    // HTML tags will be present as actual < and > characters
    const hasHTMLTags = /<(p|h1|h2|h3|ul|li|strong|em)>/.test(text);

    if (hasHTMLTags) {
        // Content is already properly formatted HTML, return as-is
        return text;
    }

    // Otherwise, convert markdown to HTML
    return formatMarkdown(text);
}

function addAIMessage(content, htmlContent = '') {
    const messageDiv = document.createElement('div');
    messageDiv.className = 'message ai';

    const avatarDiv = document.createElement('div');
    avatarDiv.className = 'message-avatar';
    avatarDiv.textContent = '🤖';

    const contentDiv = document.createElement('div');
    contentDiv.className = 'message-content';

    if (htmlContent) {
        // Use provided HTML content
        contentDiv.innerHTML = htmlContent;
    } else {
        // Check if content is HTML
        const isHTML = /<(p|h[123]|ul|li|strong|em)>/.test(content);
        if (isHTML) {
            contentDiv.innerHTML = content;
        } else {
            contentDiv.innerHTML = formatMarkdown(content);
        }
    }

    messageDiv.appendChild(avatarDiv);
    messageDiv.appendChild(contentDiv);
    chatMessages.appendChild(messageDiv);
    scrollToBottom();
}

function addStreamingMessage(content) {
    const messageDiv = document.createElement('div');
    messageDiv.className = 'message ai streaming';
    messageDiv.id = `streaming-msg-${Date.now()}`;

    const contentDiv = document.createElement('div');
    contentDiv.className = 'message-content';

    // Check if content is HTML
    const isHTML = /<(p|h[123]|ul|li|strong|em)>/.test(content);
    if (isHTML) {
        contentDiv.innerHTML = content;
    } else {
        contentDiv.innerHTML = formatMarkdown(content);
    }

    const avatarDiv = document.createElement('div');
    avatarDiv.className = 'message-avatar';
    avatarDiv.textContent = '🤖';

    messageDiv.appendChild(avatarDiv);
    messageDiv.appendChild(contentDiv);
    chatMessages.appendChild(messageDiv);
    scrollToBottom();
    return messageDiv.id;
}

function appendToStreamingMessage(messageId, content) {
    const messageDiv = document.getElementById(messageId);
    if (messageDiv) {
        const contentDiv = messageDiv.querySelector('.message-content');
        // Check if content is HTML - if yes, append directly without escaping
        const isHTML = /<(p|h[123]|ul|li|strong|em)>/.test(content);

        if (isHTML) {
            // Content is HTML - append directly
            contentDiv.innerHTML += content;
        } else {
            // Content is plain text or markdown - format it
            contentDiv.innerHTML += formatMarkdown(content);
        }
        scrollToBottom();
    }
}

function showDownloadOptions() {
    const downloadHTML = `
        <div class="download-buttons">
            <button onclick="handleDownload('docx')" class="download-btn">📥 Download Word</button>
        </div>
    `;
    addAIMessage('', `<div class="download-section">${downloadHTML}</div>`);
    state.currentStep = ConversationSteps.RESULTS;
}

function formatMarkdown(text) {
    if (!text) return '';

    // Escape HTML first to prevent injection. Callers that pass in HTML should
    // skip this helper and assign innerHTML directly.
    let formatted = escapeHtml(text);

    // Headers (must be at start of line)
    formatted = formatted.replace(/^### (.+)$/gm, '<h3>$1</h3>');
    formatted = formatted.replace(/^## (.+)$/gm, '<h2>$1</h2>');
    formatted = formatted.replace(/^# (.+)$/gm, '<h1>$1</h1>');

    // Bold **text**
    formatted = formatted.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');

    // Italic *text*
    formatted = formatted.replace(/\*(.+?)\*/g, '<em>$1</em>');

    // Code blocks ```text```
    formatted = formatted.replace(/```([^`]+)```/gs, '<pre><code>$1</code></pre>');

    // Inline code `text`
    formatted = formatted.replace(/`([^`]+)`/g, '<code>$1</code>');

    // Lists - group consecutive list items
    let lines = formatted.split('\n');
    let inList = false;
    let result = [];

    for (let line of lines) {
        if (line.trim().startsWith('- ')) {
            if (!inList) {
                result.push('<ul>');
                inList = true;
            }
            result.push('<li>' + line.trim().substring(2) + '</li>');
        } else {
            if (inList) {
                result.push('</ul>');
                inList = false;
            }
            // Convert double newlines to paragraphs
            if (line.trim()) {
                result.push('<p>' + line + '</p>');
            }
        }
    }

    if (inList) {
        result.push('</ul>');
    }

    return result.join('\n');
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
async function loadProfile() {
    if (!settingsBtn) return;

    try {
        const response = await fetch('/api/profile');
        if (!response.ok) {
            settingsBtn.style.display = 'none';
            return;
        }
        const data = await response.json().catch(() => null);
        if (!data || !data.success || !data.data || !data.data.user) {
            settingsBtn.style.display = 'none';
            return;
        }
        const user = data.data.user;
        const tenant = data.data.tenant || {};
        const usage = data.data.usage || {};
        const plan = tenant.plan || {};

        // Admin-only settings button
        if (user.is_admin) {
            settingsBtn.style.display = 'flex';
        } else {
            settingsBtn.style.display = 'none';
        }

        // Top-right profile button (initials + click to /profile)
        const profileBtn = document.getElementById('top-profile-btn');
        const initialsSpan = document.getElementById('top-profile-initials');
        if (profileBtn && initialsSpan) {
            const base = (user.username || user.email || '?').trim();
            const initial = base ? base[0].toUpperCase() : 'U';
            initialsSpan.textContent = initial;
            profileBtn.addEventListener('click', () => {
                window.location.href = '/profile';
            });
        }

        // Tenant/plan + simple usage indicator (ChatGPT-style plan pill text)
        const usageDiv = document.getElementById('top-usage');
        if (usageDiv) {
            const planLabel = plan.label ? String(plan.label) : 'Standard';
            const monthCount = typeof usage.events_this_month === 'number' ? usage.events_this_month : 0;
            const limit = typeof plan.monthly_event_limit === 'number' ? plan.monthly_event_limit : null;
            let planText;
            if (limit != null) {
                planText = `${planLabel} · ${monthCount} of ${limit} events this month`;
            } else {
                planText = `${planLabel} · ${monthCount} events this month`;
            }
            usageDiv.textContent = planText;
        }

        // Show upgrade button for non-enterprise plans
        const upgradeBtn = document.getElementById('top-upgrade-btn');
        if (upgradeBtn) {
            const planName = plan.name ? String(plan.name).toLowerCase() : 'standard';
            if (planName !== 'enterprise') {
                upgradeBtn.style.display = 'inline-flex';
                upgradeBtn.addEventListener('click', () => {
                    window.location.href = '/billing';
                });
            } else {
                upgradeBtn.style.display = 'none';
            }
        }
    } catch (err) {
        console.error('Failed to load profile:', err);
        settingsBtn.style.display = 'none';
    }
}

function loadHistory() {
    fetch('/api/history')
        .then(res => res.json())
        .then(data => {
            if (data.events && data.events.length > 0) {
                historyList.innerHTML = data.events.map(event => `
                    <div class="history-item">
                        <div class="history-content" onclick="loadHistoryEvent('${event.task_id}')">
                            <div class="history-title">${event.event_topic}</div>
                            <div class="history-date">${event.event_city} • ${formatDate(event.created_at)}</div>
                        </div>
                        <button class="history-delete-btn" onclick="deleteHistory(event, '${event.task_id}')" title="Delete">
                            🗑️
                        </button>
                    </div>
                `).join('');
                historyEmpty.style.display = 'none';
            } else {
                historyEmpty.style.display = 'block';
            }
        })
        .catch(err => console.error('Failed to load history:', err));
}

async function deleteHistory(event, taskId) {
    // Prevent triggering loadHistoryEvent
    event.stopPropagation();

    if (!confirm('Are you sure you want to delete this event history?')) {
        return;
    }

    try {
        const headers = await getJsonHeaders();
        const response = await fetch(`/api/history/${taskId}`, {
            method: 'DELETE',
            headers,
        });
        const data = await response.json();
        if (data.success) {
            // Reload history list
            loadHistory();
        } else {
            alert('Failed to delete history: ' + (data.error || 'Unknown error'));
        }
    } catch (err) {
        console.error('Delete failed:', err);
        alert('Failed to delete history');
    }
}

function formatDate(dateString) {
    const date = new Date(dateString);
    const now = new Date();
    const diffMs = now - date;
    const diffDays = Math.floor(diffMs / (1000 * 60 * 60 * 24));

    if (diffDays === 0) return 'Today';
    if (diffDays === 1) return 'Yesterday';
    if (diffDays < 7) return `${diffDays} days ago`;

    return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
}

function loadHistoryEvent(taskId) {
    fetch(`/api/event/${taskId}`)
        .then(res => res.json())
        .then(data => {
            if (!data.success) {
                addAIMessage("Sorry, couldn't load that event. It may have been deleted.");
                return;
            }

            resetConversation();
            state.taskId = taskId;
            state.currentStep = ConversationSteps.FOLLOW_UP;

            addAIMessage("✅ Your event plan is ready!");

            // Display venue details if available (same as original)
            if (data.venue_data && Object.keys(data.venue_data).length > 0) {
                const venueHTML = formatVenueCard(data.venue_data);
                addResultCard("📍 Venue Details", venueHTML);
            }

            // Display event plan (same as original)
            addResultCard("📋 Complete Event Plan", data.result);

            // Add download options (Word only)
            const downloadHTML = `
                <div class="download-buttons">
                    <button onclick="handleDownload('docx', '${taskId}')">📥 Download Word</button>
                </div>
            `;
            addResultCard("💾 Download Options", downloadHTML);

            // Invite follow-up questions on historical events
            addAIMessage(
                "This is a past event. You can still ask follow-up questions about this plan, " +
                "and I'll answer based on the stored details."
            );
        })
        .catch(err => {
            console.error('Error loading history event:', err);
            addAIMessage("Sorry, couldn't load that event. Please try again.");
        });
}

function saveToHistory() {
    // History is automatically saved on the backend
}

// ===== Downloads =====
function handleDownload(format, taskId = null) {
    const id = taskId || state.taskId;
    if (!id) {
        console.error('No task ID available for download');
        return;
    }

    // Format must be passed as query parameter
    const url = `/api/download/${id}?format=${format}`;

    // Create a temporary link and click it to trigger download
    const link = document.createElement('a');
    link.href = url;
    link.download = `event_plan.${format}`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
}

// ===== Utility Functions =====
function resetConversation() {
    const preservedModelKey = state.modelKey || 'basic';
    const preservedCsrfToken = state.csrfToken || null;
    chatMessages.innerHTML = '';
    state = {
        currentStep: ConversationSteps.WELCOME,
        eventData: {},
        taskId: null,
        statusCheckInterval: null,
        modelKey: preservedModelKey,
        planningPreferences: {
            risk_tolerance: 'medium',
            quality_mode: 'high',
            style: 'detailed',
        },
        constraints: {
            accessibility: '',
            must_include: [],
            must_exclude: [],
        },
        csrfToken: preservedCsrfToken,
    };
    if (state.statusCheckInterval) {
        clearInterval(state.statusCheckInterval);
    }
    startConversation();
}

async function handleLogout() {
    if (confirm('Are you sure you want to logout?')) {
        try {
            const headers = await getJsonHeaders();
            const response = await fetch('/api/logout', {
                method: 'POST',
                headers,
            });

            if (response.ok) {
                window.location.href = '/login';
            } else {
                alert('Logout failed. Please try again.');
            }
        } catch (error) {
            console.error('Logout error:', error);
            alert('Logout failed. Please try again.');
        }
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

function detectFollowUpMode(input) {
    const q = (input || '').toLowerCase();
    if (
        q.includes('budget') ||
        q.includes('cost') ||
        q.includes('reallocate') ||
        q.includes('optimize')
    ) {
        return 're-optimize-budget';
    }
    if (
        q.includes('risk') ||
        q.includes('contingency') ||
        q.includes('mitigation')
    ) {
        return 'risk-review';
    }
    return 'explain';
}

async function getCsrfToken() {
    if (state.csrfToken) {
        return state.csrfToken;
    }
    const response = await fetch('/api/csrf-token');
    if (!response.ok) {
        return null;
    }
    const headerToken = response.headers.get('X-CSRF-Token');
    const data = await response.json().catch(() => null);
    state.csrfToken = headerToken || (data && data.csrf_token) || null;
    return state.csrfToken;
}

async function getJsonHeaders() {
    const headers = {
        'Content-Type': 'application/json',
    };
    const csrfToken = await getCsrfToken();
    if (csrfToken) {
        headers['X-CSRF-Token'] = csrfToken;
    }
    return headers;
}
