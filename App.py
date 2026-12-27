import datetime
import re
import streamlit as st
from google import genai
from google.genai import types

st.set_page_config(page_title="YN-12 AI Agent", page_icon="🤖", layout="centered")

# 1. Load your secret API key safely
if "GEMINI_API_KEY" not in st.secrets:
    st.error("⚠️ Missing GEMINI_API_KEY! Add it in Streamlit App Settings -> Secrets.")
    st.stop()

client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])

# 2. Initialize memory for each visitor
if "messages" not in st.session_state:
    st.session_state.messages = []
if "notes" not in st.session_state:
    st.session_state.notes = {}
if "tools_used" not in st.session_state:
    st.session_state.tools_used = []

# ==========================================
# 3. YOUR CUSTOM TOOLS (THE AGENT'S HANDS)
# ==========================================
def get_current_time() -> str:
    """Returns the current date and time in IST (India Standard Time)."""
    st.session_state.tools_used.append("🕒 get_current_time")
    ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
    now = datetime.datetime.now(ist)
    return now.strftime("%A, %B %d, %Y at %I:%M:%S %p IST")

def calculate_math(expression: str) -> str:
    """Evaluates a basic math expression accurately."""
    st.session_state.tools_used.append("🧮 calculate_math")
    if not re.match(r'^[0-9+\-*/().%\s*]+$', expression):
        return "Error: Only basic math numbers and operators (+, -, *, /, **) are allowed."
    try:
        return str(eval(expression))
    except Exception as e:
        return f"Math error: {e}"

def save_note(filename: str, content: str) -> str:
    """Saves a text note or study summary so the user can view and download it."""
    safe_name = re.sub(r'[^a-zA-Z0-9_.-]', '_', filename)
    st.session_state.tools_used.append(f"📝 save_note ({safe_name})")
    st.session_state.notes[safe_name] = content
    return f"Successfully saved note '{safe_name}' to the sidebar!"

def create_agent():
    return client.chats.create(
        model="gemini-3.5-flash-lite",
        config=types.GenerateContentConfig(
            system_instruction=(
                "You are YN-12, a hype, super-helpful AI agent built by a 12th grader. "
                "Whenever the user asks for the time, math calculations, or wants to save a note, "
                "ALWAYS call your tools instead of guessing!"
            ),
            tools=[get_current_time, calculate_math, save_note],
        ),
    )

if "agent" not in st.session_state:
    st.session_state.agent = create_agent()

# ==========================================
# 4. WEBSITE SIDEBAR (NOTES + RESET)
# ==========================================
with st.sidebar:
    st.header("🤖 YN-12 Controls")
    if st.button("🗑️ Start New Chat", use_container_width=True):
        st.session_state.messages = []
        st.session_state.agent = create_agent()
        st.rerun()

    st.divider()
    st.subheader("📝 Saved Notes")
    if not st.session_state.notes:
        st.caption("Ask me to save a study note and it will appear right here!")
    else:
        for fname, text in st.session_state.notes.items():
            with st.expander(f"📄 {fname}"):
                st.write(text)
                st.download_button(
                    label="⬇️ Download .txt",
                    data=text,
                    file_name=fname,
                    mime="text/plain",
                    key=f"dl_{fname}",
                )

# ==========================================
# 5. MAIN CHAT WEBSITE UI
# ==========================================
st.title("🤖 JARVIS-12")
st.caption("Independent AI Agent • Powered by custom Python tools")

# Show chat history
for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        if msg.get("tools"):
            st.caption(f"🛠️ Used: {', '.join(msg['tools'])}")
        st.markdown(msg["content"])

# Chat input box at the bottom
if prompt := st.chat_input("Ask me the time, tough math, or to save a study note..."):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        st.session_state.tools_used = []
        with st.spinner("Thinking & checking tools..."):
            try:
                response = st.session_state.agent.send_message(prompt)
                reply = response.text or "Done!"
            except Exception as e:
                reply = f"⚠️ Oops, hit a small bump (wait 10 sec if rate limited): {e}"

        used = list(st.session_state.tools_used)
        if used:
            st.caption(f"🛠️ Used: {', '.join(used)}")
        st.markdown(reply)

        st.session_state.messages.append({
            "role": "assistant",
            "content": reply,
            "tools": used,
        })
        # Refresh sidebar immediately if a note was saved
        if any("save_note" in t for t in used):
            st.rerun()
