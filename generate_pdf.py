"""Regenerate D2C_Agent_System_Overview.pdf from SYSTEM_OVERVIEW.md content."""

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from reportlab.lib import colors
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    HRFlowable, PageBreak, KeepTogether,
)
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_JUSTIFY

PAGE_W, PAGE_H = A4
MARGIN = 2 * cm

# ── Colour palette ──────────────────────────────────────────────────────────
DARK      = colors.HexColor("#1a1a2e")
ACCENT    = colors.HexColor("#e94560")
MID       = colors.HexColor("#16213e")
LIGHT_BG  = colors.HexColor("#f8f9fc")
BORDER    = colors.HexColor("#dce1ea")
TEXT      = colors.HexColor("#2d2d2d")
MUTED     = colors.HexColor("#6b7280")
CODE_BG   = colors.HexColor("#f1f5f9")
CODE_FG   = colors.HexColor("#1e293b")
TH_BG     = colors.HexColor("#1a1a2e")
TH_FG     = colors.white
ALT_ROW   = colors.HexColor("#f0f4ff")

styles = getSampleStyleSheet()

def s(name, **kw):
    base = styles[name] if name in styles else styles["Normal"]
    return ParagraphStyle(name + str(id(kw)), parent=base, **kw)

# Named styles
H1 = s("Heading1", fontSize=26, textColor=DARK, spaceAfter=6, fontName="Helvetica-Bold",
        leading=30)
H2 = s("Heading2", fontSize=15, textColor=MID, spaceBefore=18, spaceAfter=6,
        fontName="Helvetica-Bold", leading=19)
H3 = s("Heading3", fontSize=12, textColor=DARK, spaceBefore=10, spaceAfter=4,
        fontName="Helvetica-Bold", leading=15)
BODY = s("Normal", fontSize=10, textColor=TEXT, leading=15, spaceAfter=5,
         fontName="Helvetica", alignment=TA_JUSTIFY)
BULLET = s("Normal", fontSize=10, textColor=TEXT, leading=15, spaceAfter=3,
           fontName="Helvetica", leftIndent=14, firstLineIndent=-10)
CAPTION = s("Normal", fontSize=8.5, textColor=MUTED, leading=12, fontName="Helvetica-Oblique")
CODE = s("Normal", fontSize=8.5, textColor=CODE_FG, leading=13, fontName="Courier",
         backColor=CODE_BG, leftIndent=10, rightIndent=10, spaceBefore=4, spaceAfter=4,
         borderPadding=(4, 6, 4, 6))
SUB_BODY = s("Normal", fontSize=10, textColor=TEXT, leading=15, spaceAfter=4,
             fontName="Helvetica", leftIndent=20)

FOOTER_STYLE = s("Normal", fontSize=8, textColor=MUTED, fontName="Helvetica",
                 alignment=TA_CENTER)

# ── Page template with header/footer ────────────────────────────────────────
class NumberedCanvas:
    pass  # handled via onPage callback

PAGE_NUM = [0]

def on_page(canvas, doc):
    PAGE_NUM[0] += 1
    canvas.saveState()
    # top bar
    canvas.setFillColor(DARK)
    canvas.rect(0, PAGE_H - 1.1 * cm, PAGE_W, 1.1 * cm, fill=1, stroke=0)
    canvas.setFillColor(colors.white)
    canvas.setFont("Helvetica-Bold", 9)
    canvas.drawString(MARGIN, PAGE_H - 0.72 * cm, "D2C Agent System Overview")
    canvas.setFont("Helvetica", 9)
    canvas.drawRightString(PAGE_W - MARGIN, PAGE_H - 0.72 * cm, f"Page {PAGE_NUM[0]}")
    # bottom line
    canvas.setStrokeColor(BORDER)
    canvas.setLineWidth(0.5)
    canvas.line(MARGIN, 1.2 * cm, PAGE_W - MARGIN, 1.2 * cm)
    canvas.setFillColor(MUTED)
    canvas.setFont("Helvetica", 7.5)
    canvas.drawCentredString(PAGE_W / 2, 0.75 * cm, "D2C Agent System — Internal Documentation — May 2026")
    canvas.restoreState()

# ── Table helpers ────────────────────────────────────────────────────────────
TH_STYLE = s("Normal", fontSize=9.5, textColor=TH_FG, fontName="Helvetica-Bold",
             leading=13, alignment=TA_CENTER)
TD_STYLE = s("Normal", fontSize=9.5, textColor=TEXT, fontName="Helvetica",
             leading=13, leftIndent=4)

def make_table(headers, rows, col_widths=None):
    if col_widths is None:
        usable = PAGE_W - 2 * MARGIN
        col_widths = [usable / len(headers)] * len(headers)

    header_row = [Paragraph(h, TH_STYLE) for h in headers]
    data = [header_row]
    for i, row in enumerate(rows):
        data.append([Paragraph(str(cell), TD_STYLE) for cell in row])

    ts = TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), TH_BG),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ALT_ROW]),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ])
    return Table(data, colWidths=col_widths, style=ts, hAlign="LEFT",
                 repeatRows=1)

def bullet(text):
    return Paragraph(f"• {text}", BULLET)

def sp(n=1):
    return Spacer(1, n * 0.3 * cm)

def hr():
    return HRFlowable(width="100%", thickness=0.5, color=BORDER,
                      spaceAfter=8, spaceBefore=8)

def code_block(text):
    lines = text.strip().split("\n")
    paras = [Paragraph(ln.replace(" ", "&nbsp;"), CODE) for ln in lines]
    return paras

# ── Cover page ───────────────────────────────────────────────────────────────
def cover():
    usable_w = PAGE_W - 2 * MARGIN
    story = []

    # Hero banner
    banner_data = [[Paragraph(
        '<font size="28" color="white"><b>D2C AI Agent</b></font><br/>'
        '<font size="16" color="#aab4cc">Complete System Overview</font>',
        s("Normal", alignment=TA_CENTER, leading=36)
    )]]
    banner = Table(banner_data, colWidths=[usable_w],
                   style=TableStyle([
                       ("BACKGROUND", (0, 0), (-1, -1), DARK),
                       ("TOPPADDING", (0, 0), (-1, -1), 32),
                       ("BOTTOMPADDING", (0, 0), (-1, -1), 32),
                       ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                   ]))
    story.append(banner)
    story.append(sp(2))

    story.append(Paragraph("What This System Is", H2))
    story.append(Paragraph(
        "This is an AI-powered sales recovery and retention agent for D2C (Direct-to-Consumer) brands. "
        "It automatically contacts customers who abandoned their cart, has real conversations with them "
        "over WhatsApp, makes voice calls, and brings them back to complete their purchase — all without "
        "any human involvement unless needed.",
        BODY))
    story.append(Paragraph(
        "Think of it as hiring a 24/7 AI sales advisor who knows your product deeply, speaks in your "
        "brand voice, handles objections, and follows up at the perfect time.",
        BODY))
    story.append(sp())
    story.append(hr())

    # Big Picture flow
    story.append(Paragraph("The Big Picture — How It All Connects", H2))
    flow_rows = [
        ["Client's Shopify / WooCommerce / Quiz Platform"],
        ["↓  (webhook — automatic)"],
        ["Your D2C Agent Server"],
        ["↓  AI Strategist picks approach"],
        ["AI Brain (LLM — Fast or Reasoning tier)"],
        ["↓                           ↓"],
        ["WhatsApp (AiSensy/Wati)     Voice Call (Bolna AI)"],
        ["↓"],
        ["Customer replies → AI Conversation → Purchase"],
    ]
    for row in flow_rows:
        story.append(Paragraph(row[0], s("Normal", fontSize=10, fontName="Courier",
                                          textColor=MID, leading=16, leftIndent=20)))
    story.append(sp())
    story.append(PageBreak())
    return story

# ── Section builders ─────────────────────────────────────────────────────────
def section_entry_points():
    story = [Paragraph("Process 1 — How a Sequence Starts", H2)]
    story.append(Paragraph(
        "There are two ways a customer enters the recovery pipeline. Both funnel into the same "
        "follow-up engine from Step 2 onwards.", BODY))

    story.append(Paragraph("Entry Point A — Cart Abandoned", H3))
    story.append(Paragraph(
        "The brand's Shopify or WooCommerce store sends a webhook the moment a cart is abandoned. "
        "The system gets: customer name, phone, cart items, cart value, repeat buyer flag.", BODY))

    story.append(Paragraph("Entry Point B — Quiz Completed", H3))
    story.append(Paragraph(
        "Many D2C brands run a hair/skin/health concern quiz before showing products. When a visitor "
        "completes it, a webhook fires with their answers — e.g. concern=thinning, age_band=25_35, "
        "duration_of_concern=2 years.", BODY))
    story.append(Paragraph(
        "Quiz answers do significantly more work than a cart payload:", BODY))
    for b in [
        "The Strategist uses them to understand the <i>root concern</i>, not just what the customer clicked on",
        "The profile derives life_stage, concern_urgency, and sets decision_style=researcher",
        "All messages are personalised to their specific answers",
        "A quiz lead with duration=2 years is treated as a chronic sceptic → trust_build strategy, zero pitch in message 1",
    ]:
        story.append(bullet(b))
    story.append(sp())

    story.append(Paragraph("When a Customer Does Both — Quiz + Cart Merge", H3))
    story.append(Paragraph(
        "If the same customer fills the quiz <i>and then</i> abandons a cart, the system merges the "
        "two signals instead of running two separate sequences:", BODY))
    for i, b in enumerate([
        "When the cart webhook arrives, the system looks up any prior quiz sequence for that phone",
        "The quiz answers (concern, age_band, duration_of_concern etc.) are merged into the cart's intent",
        "The quiz sequence is suppressed and its scheduled jobs are cancelled — only one sequence continues",
        "Result: a single cart recovery sequence that knows both what they left in the cart and why they came — the most personalised possible combination",
    ], 1):
        story.append(Paragraph(f"{i}. {b}", SUB_BODY))
    story.append(sp(0.5))
    example_data = [[
        Paragraph("<b>Without merge</b>", TD_STYLE),
        Paragraph('"You left DHT Blocker behind. Still thinking about it?"', TD_STYLE),
    ],[
        Paragraph("<b>With merge</b>", TD_STYLE),
        Paragraph('"You mentioned dealing with hairfall for 2 years — DHT Blocker is specifically formulated for that. You left it in your cart."', TD_STYLE),
    ]]
    story.append(Table(example_data,
        colWidths=[(PAGE_W - 2*MARGIN)*0.25, (PAGE_W - 2*MARGIN)*0.75],
        style=TableStyle([
            ("BACKGROUND", (0, 0), (0, -1), LIGHT_BG),
            ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ])))
    story.append(sp())
    story.append(hr())
    return story

def section_followup():
    story = [Paragraph("Process 2 — The Follow-Up Sequence (5 Steps Total)", H2)]
    headers = ["Step", "When", "What Happens"]
    rows = [
        ["Step 0", "Immediately", "First personalised WhatsApp message"],
        ["Step 1", "4 hours later", "Follow-up with a different angle"],
        ["Step 2", "3 days later", "Objection handling or social proof"],
        ["Step 3", "7 days later", "Final text nudge"],
        ["Step 4", "8 days later", "AI Voice call via Bolna"],
    ]
    w = PAGE_W - 2 * MARGIN
    story.append(make_table(headers, rows, [w*0.15, w*0.2, w*0.65]))
    story.append(Paragraph(
        "<i>Demo mode: steps fire at 10s / 20s / 30s / 40s instead of real delays.</i>", CAPTION))
    story.append(sp())

    story.append(Paragraph("Smart gates applied at every step:", H3))
    gates = [
        ("Gate 1 — Suppressed", "Is the sequence cancelled / completed / suppressed?"),
        ("Gate 2 — Blacklisted", "Is this phone on the opt-out list?"),
        ("Gate 3 — Active conversation", "Is the customer in a live chat or handed off to a human?"),
        ("Gate 4 — Send window", "Is it within the brand's allowed send window? (default 9am–9pm)"),
        ("Gate 5 — Daily cap", "Has the daily message cap been hit for this sequence?"),
        ("Gate 6 — Session template", "For returning customers after 24h silence, requires WhatsApp template"),
    ]
    story.append(make_table(["Gate", "What It Checks"], gates,
                            [(PAGE_W-2*MARGIN)*0.32, (PAGE_W-2*MARGIN)*0.68]))
    story.append(sp())
    story.append(hr())
    return story

def section_conversation():
    story = [Paragraph("Process 3 — WhatsApp Conversation (The AI Sales Advisor)", H2)]
    story.append(Paragraph(
        "When a customer replies to any message, the system immediately checks three signals:", BODY))

    for title, desc in [
        ("1. Opt-Out Detection",
         "In 9 Indian languages (English, Hindi, Tamil, Telugu, Kannada, Malayalam, Bengali, Gujarati, "
         "Marathi) — if they say STOP / बंद / நிறுத்து etc., phone blacklisted instantly, all jobs "
         "cancelled, polite confirmation sent."),
        ("2. Human Handoff Trigger",
         '"Refund", "complaint", "speak to a manager", "lawsuit" → sequence marked handed_off, all '
         "future jobs cancelled, a 4-line AI brief sent to your support team."),
        ("3. Hot Lead Signal",
         '"How do I pay", "ready to order", "buy now" → brand alerted immediately, AI removes all '
         "friction and provides one clear checkout link."),
    ]:
        story.append(Paragraph(f"<b>{title}</b>", H3))
        story.append(Paragraph(desc, BODY))

    story.append(Paragraph("If none of the above — AI Conversation Engine:", H3))
    for b in [
        "Reads full conversation history (last 10 turns)",
        "Detects language from Unicode script ranges (Hindi, Tamil, Bengali, Telugu, Kannada, Malayalam, Gujarati, Punjabi) and replies in that language",
        "Knows objections raised before (price, efficacy, competitors, delivery, timing)",
        "Follows the strategy brief — tone, angle, what to avoid",
        "Never invents product claims — only uses what you provide in product knowledge",
        "If asked 'are you AI?' — gives an honest answer, never lies",
    ]:
        story.append(bullet(b))
    story.append(sp())

    story.append(Paragraph("Smart Reasoning Tier — Automatic Selection", H3))
    story.append(Paragraph(
        "The system picks between two AI models per reply based on conversation complexity:", BODY))
    headers = ["Tier", "Model", "When It's Used"]
    rows = [
        ["Fast", "LLaMA 70B (Groq)", "First-time customer, simple questions, conversation ≤ 4 turns"],
        ["Reasoning", "DeepSeek R1 (Groq)", "Returning customer, prior objections on record, OBJECTING/CONSIDERING stage, conversation > 4 turns"],
    ]
    w = PAGE_W - 2 * MARGIN
    story.append(make_table(headers, rows, [w*0.12, w*0.28, w*0.6]))
    story.append(Paragraph(
        "The reasoning tier uses chain-of-thought thinking internally before generating its reply — "
        "the thinking is stripped before sending. Customers only see the final message.",
        CAPTION))
    story.append(sp())

    story.append(Paragraph("Structured Output — Every Reply Returns Stage + Emotion", H3))
    story.append(Paragraph(
        "Every AI reply is a JSON object, not just a plain string:", BODY))
    for line in ['{ "stage": "CONSIDERING",', '  "emotion": "skeptical",',
                 '  "message": "Honestly, 2 years is a long time..." }']:
        story.append(Paragraph(line, CODE))
    story.append(Paragraph(
        "stage and emotion are logged and feed into the next sequence's strategy — if a customer "
        "is OBJECTING across multiple sessions, the Strategist opens with trust-building next time.",
        BODY))
    story.append(sp())
    story.append(hr())
    return story

def section_voice():
    story = [Paragraph("Process 4 — Voice Call via Bolna AI (Step 4)", H2)]
    story.append(Paragraph(
        "If the customer never replied to any WhatsApp message after 8 days, the system places an "
        "AI voice call via Bolna AI.", BODY))
    headers = ["Outcome", "What System Does"]
    rows = [
        ["Customer answers and talks", "Saves transcript, updates CRM, marks as answered"],
        ["Goes to voicemail", "Sends a follow-up WhatsApp message immediately"],
        ["No answer", "Retries up to 3 times with increasing delay, then sends WhatsApp fallback"],
    ]
    w = PAGE_W - 2 * MARGIN
    story.append(make_table(headers, rows, [w*0.38, w*0.62]))
    story.append(Paragraph(
        "The voice agent uses Bolna AI with ElevenLabs TTS. It speaks with the customer's name and "
        "references the specific product they abandoned — same personalisation as the WhatsApp sequence.",
        BODY))
    story.append(sp())
    story.append(hr())
    return story

def section_purchase():
    story = [Paragraph("Process 5 — Purchase Recovery (Order Created)", H2)]
    story.append(Paragraph(
        "When the customer actually buys, Shopify / WooCommerce fires an order-created webhook. "
        "The system:", BODY))
    for b in [
        "Finds all active sequences for that phone and marks them all suppressed — no more messages",
        "Records which step (0–4) converted the customer (attribution tracking)",
        "Updates the customer profile with purchase history, products bought, spend",
        "Schedules a replenishment sequence for D+45 — a warm reorder nudge before they run out",
    ]:
        story.append(bullet(b))
    story.append(sp())
    story.append(hr())
    return story

def section_crm():
    story = [Paragraph("Process 6 — Customer Memory (CRM)", H2)]
    story.append(Paragraph(
        "Every interaction enriches the customer profile stored in the database. The next time "
        "the same customer abandons a cart — even months later — the Strategist reads all of this "
        "and picks a completely different angle from whatever didn't work before.", BODY))
    headers = ["Signal", "What's Stored"]
    rows = [
        ["Language style", "Detected from their message text"],
        ["Objections raised", "Price / efficacy / ingredient / delivery / competitor / timing"],
        ["Preferred send hour", "Derived from their reply timestamps — messages timed to match"],
        ["Products owned", "Updated on every purchase"],
        ["What worked", "Strategy type + step that converted"],
        ["What didn't work", "Strategy that failed + reason"],
        ["Voice call transcripts", "Full transcript stored and analysed for signals"],
        ["Conversation stage/emotion", "Logged from structured AI output across sessions"],
    ]
    w = PAGE_W - 2 * MARGIN
    story.append(make_table(headers, rows, [w*0.32, w*0.68]))
    story.append(sp())
    story.append(hr())
    return story

def section_dashboard():
    story = [Paragraph("Process 7 — Admin Dashboard", H2)]
    headers = ["Tab", "What You See"]
    rows = [
        ["Live Stats", "Total sequences, active, recovered, opted out, messages sent, retry queue status"],
        ["Sequences", "Every customer sequence with status. Filter and cancel manually"],
        ["Queue", "All retry items — pending, succeeded, dead — with message previews"],
        ["Conversations", "Full WhatsApp history per customer. Send manual admin replies"],
        ["CRM", "Full profile per customer — purchase history, objections, voice transcripts"],
        ["Customers", "Look up by phone. Manually suppress if needed"],
    ]
    w = PAGE_W - 2 * MARGIN
    story.append(make_table(headers, rows, [w*0.22, w*0.78]))
    story.append(sp())
    story.append(hr())
    return story

def section_setup():
    story = [Paragraph("What the Client Needs to Do", H2)]
    for i, b in enumerate([
        "Share Shopify / WooCommerce access → register two webhooks (cart abandoned + order created) — 5 minutes",
        "Fill in brand details → brand voice, product knowledge, checkout URL in the config",
        "Connect WhatsApp → AiSensy or Wati API key",
        "That's it — the system runs itself from there",
    ], 1):
        story.append(Paragraph(f"{i}. {b}", SUB_BODY))
    story.append(sp())
    story.append(hr())
    return story

def section_tech():
    story = [Paragraph("Tech Stack", H2)]
    headers = ["Layer", "Technology"]
    rows = [
        ["Backend server", "FastAPI (Python)"],
        ["Database", "PostgreSQL (production) / SQLite (dev/test)"],
        ["AI — Fast tier", "LLaMA 70B via Groq"],
        ["AI — Reasoning tier", "DeepSeek R1 via Groq"],
        ["AI — Premium tier", "Anthropic Claude / OpenAI (configurable)"],
        ["WhatsApp", "AiSensy or Wati"],
        ["Voice calls", "Bolna AI (ElevenLabs TTS — Muthu voice)"],
        ["Scheduler", "APScheduler (background jobs)"],
        ["Admin UI", "React 19 + Vite + Tailwind CSS"],
        ["Hosting", "Any VPS / cloud server"],
    ]
    w = PAGE_W - 2 * MARGIN
    story.append(make_table(headers, rows, [w*0.35, w*0.65]))
    story.append(sp())
    story.append(hr())
    return story

def section_pitch():
    story = [Paragraph("What You're Selling to the Client", H2)]
    headers = ["Feature", "Benefit"]
    rows = [
        ["Instant cart recovery", "Catches customers while purchase intent is still high"],
        ["5-step automated sequence", "Multiple touchpoints without any manual work"],
        ["AI conversations", "Handles objections 24/7 in the customer's own language"],
        ["Voice calls", "The only system that also calls customers"],
        ["Multi-language", "Hindi, Tamil, Telugu, English — auto-detected per customer"],
        ["Quiz-to-cart merge", "Combines product context + personal concern — hyper-personalised messages"],
        ["Smart reasoning AI", "DeepSeek R1 kicks in for complex objections and returning customers"],
        ["Purchase detection", "Never messages someone who already bought"],
        ["Retry queue", "No message ever silently fails"],
        ["CRM memory", "Gets smarter with every customer interaction"],
        ["Full dashboard", "Client can see everything happening in real time"],
        ["Replenishment", "Drives repeat purchases automatically"],
    ]
    w = PAGE_W - 2 * MARGIN
    story.append(make_table(headers, rows, [w*0.38, w*0.62]))
    story.append(sp(2))

    # One-line pitch box
    pitch_data = [[Paragraph(
        '<font size="12" color="white"><b>"Your brand gets a 24/7 AI sales advisor on WhatsApp and phone, '
        "in the customer's language, that recovers abandoned carts, merges quiz intelligence, "
        'and builds customer relationships — fully automated."</b></font>',
        s("Normal", alignment=TA_CENTER, leading=18)
    )]]
    pitch = Table(pitch_data, colWidths=[PAGE_W - 2 * MARGIN],
                  style=TableStyle([
                      ("BACKGROUND", (0, 0), (-1, -1), ACCENT),
                      ("TOPPADDING", (0, 0), (-1, -1), 18),
                      ("BOTTOMPADDING", (0, 0), (-1, -1), 18),
                      ("LEFTPADDING", (0, 0), (-1, -1), 20),
                      ("RIGHTPADDING", (0, 0), (-1, -1), 20),
                  ]))
    story.append(pitch)
    return story

# ── Build ────────────────────────────────────────────────────────────────────
PAGE_NUM[0] = 0

doc = SimpleDocTemplate(
    "D2C_Agent_System_Overview.pdf",
    pagesize=A4,
    leftMargin=MARGIN, rightMargin=MARGIN,
    topMargin=1.6 * cm, bottomMargin=1.8 * cm,
)

story = []
story += cover()
story += section_entry_points()
story += section_followup()
story += section_conversation()
story += section_voice()
story += section_purchase()
story += section_crm()
story += section_dashboard()
story += section_setup()
story += section_tech()
story += section_pitch()

doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
print("PDF generated: D2C_Agent_System_Overview.pdf")
