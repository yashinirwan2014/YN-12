import datetime
import json
import re
import urllib.parse
import urllib.request
import streamlit as st
from ddgs import DDGS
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
# 3. YN-12'S CUSTOM TOOLS (THE AGENT'S HANDS)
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

def search_wikipedia(topic: str) -> str:
    """Searches Wikipedia for accurate encyclopedic facts, definitions, and summaries."""
    st.session_state.tools_used.append(f"📚 search_wikipedia ({topic})")
    headers = {"User-Agent": "YN12-Agent/1.0 (student-project)"}
    try:
        search_url = (
            "https://en.wikipedia.org/w/api.php?action=query&list=search"
            f"&srsearch={urllib.parse.quote(topic)}&format=json&srlimit=1"
        )
        req = urllib.request.Request(search_url, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        hits = data.get("query", {}).get("search", [])
        if not hits:
            return f"No Wikipedia page found for '{topic}'."

        title = hits[0]["title"].replace(" ", "_")
        summary_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(title)}"
        req2 = urllib.request.Request(summary_url, headers=headers)
        with urllib.request.urlopen(req2, timeout=10) as resp2:
            page = json.loads(resp2.read().decode("utf-8"))

        extract = page.get("extract", "No summary available.")
        url = page.get("content_urls", {}).get("desktop", {}).get("page", "")
        return f"Title: {page.get('title', title)}\nSummary: {extract}\nLink: {url}"
    except Exception as e:
        return f"Wikipedia search error: {e}"

def search_web(query: str) -> str:
    """Searches the live internet for recent news, current facts, or anything on the web."""
    st.session_state.tools_used.append(f"🌐 search_web ({query})")
    try:
        results = DDGS().text(query, max_results=5)
        if not results:
            return "No web results found."
        formatted = []
        for r in results:
            formatted.append(
                f"- {r.get('title', '')}\n  {r.get('body', '')}\n  Source: {r.get('href', '')}"
            )
        return "\n\n".join(formatted)
    except Exception as e:
        return f"Live web search hit a temporary limit ({e}). Try search_wikipedia instead!"

def create_agent():
    return client.chats.create(
        model="gemini-3.5-flash-lite",
        config=types.GenerateContentConfig(
            system_instruction=(
                "You are YN-12, a smart, energetic AI agent built by a 12th grader. "
                "You have tools for live time, accurate math, saving notes, Wikipedia search, "
                "and live internet web search. For recent news, real-time info, or facts you aren't "
                "100% sure about, ALWAYS use search_web or search_wikipedia and include source links!"
            ),
            tools=[
                get_current_time,
                calculate_math,
                save_note,
                search_wikipedia,
                search_web,
            ],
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
        st.caption("Ask YN-12 to save a study note and it will appear right here!")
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
st.title("🤖 YN-12")
st.caption("Independent AI Agent • Live Web Search + Wikipedia + Custom Tools")

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        if msg.get("tools"):
            st.caption(f"🛠️ Used: {', '.join(msg['tools'])}")
        st.markdown(msg["content"])

if prompt := st.chat_input("Ask YN-12 to search the web, Wikipedia, math, or save notes..."):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        st.session_state.tools_used = []
        with st.spinner("YN-12 is thinking & searching..."):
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
        if any("save_note" in t for t in used):
            st.rerun()
