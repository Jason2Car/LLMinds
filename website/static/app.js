let sessionId = null;
let items = [];
let picked = [];       // current top picks, most important first
let topN = 3;          // how many items to pick (set by the server)
let started = false;   // the chat has begun (the initial ranking is locked in)
let busy = false;      // waiting on the server
let remaining = 0;     // messages left

const $ = (id) => document.getElementById(id);
const names = {};

async function post(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId, ...body }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "Request failed");
  return data;
}

function show(section) {
  for (const id of ["consent-section", "play-section", "survey-section", "done-section"]) {
    $(id).hidden = id !== section;
  }
}

// The ranking panel. The chat controls depend on it, so it refreshes them.
function renderList() {
  const locked = busy && !started;  // don't change picks while the opening message loads
  const list = $("picked-list");
  list.innerHTML = "";
  for (let i = 0; i < topN; i++) {
    const li = document.createElement("li");
    const id = picked[i];
    if (id === undefined) {
      li.className = "empty";
      li.innerHTML = `<strong>${i + 1}.</strong><span class="name">Tap an item below to add it</span>`;
    } else {
      li.innerHTML = `<strong>${i + 1}.</strong><span class="name">${names[id]}</span>
        <span class="arrows"><button data-d="-1" title="Move up">&uarr;</button>
        <button data-d="1" title="Move down">&darr;</button>
        <button data-remove title="Remove">&times;</button></span>`;
      li.querySelectorAll("button").forEach((btn) => (btn.disabled = locked));
      li.querySelectorAll("button[data-d]").forEach((btn) =>
        btn.addEventListener("click", () => move(i, i + Number(btn.dataset.d))));
      li.querySelector("button[data-remove]").addEventListener("click", () => {
        picked.splice(i, 1);
        renderList();
      });
    }
    list.appendChild(li);
  }

  const pool = $("pool-list");
  pool.innerHTML = "";
  const full = picked.length >= topN;
  items.filter((it) => !picked.includes(it.id)).forEach((it) => {
    const li = document.createElement("li");
    const btn = document.createElement("button");
    btn.textContent = it.name;
    btn.disabled = full || locked;
    btn.addEventListener("click", () => {
      picked.push(it.id);
      renderList();
    });
    li.appendChild(btn);
    pool.appendChild(li);
  });

  $("rank-submit").disabled = picked.length !== topN || busy;
  refreshChat();
}

function move(from, to) {
  if (to < 0 || to >= picked.length || from === to) return;
  picked.splice(to, 0, picked.splice(from, 1)[0]);
  renderList();
}

// Chat controls follow three things: the chat has started, the server isn't
// busy, and the participant has a full top 3 (it is sent with every message).
function refreshChat() {
  const full = picked.length === topN;
  const canSend = started && !busy && remaining > 0 && full;
  $("chat-input").disabled = !canSend;
  $("chat-form").querySelector("button").disabled = !canSend;
  $("chat-done").disabled = !started || busy || !full;
  $("chat-remaining").textContent = !started ? ""
    : remaining <= 0 ? "Message limit reached. Finish when you're ready."
    : !full ? `Choose ${topN} items above to keep chatting.`
    : `${remaining} message${remaining === 1 ? "" : "s"} left`;
}

function addMessage(role, text) {
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.textContent = text;
  $("chat-log").appendChild(div);
  div.scrollIntoView({ block: "end" });
  return div;
}

// Placeholder bubble shown while the crewmate's reply is being generated.
function addThinking() {
  const div = addMessage("assistant", "Thinking");
  div.classList.add("thinking");
  return div;
}

async function start() {
  const data = await post("/api/start", {});
  sessionId = data.session_id;
  items = data.items;
  items.forEach((it) => (names[it.id] = it.name));
  topN = data.top_n;
  picked = [];
  remaining = data.max_messages;
  $("scenario").textContent = data.scenario;
  $("rank-title").textContent = `Your top ${topN}`;
  $("picked-title").textContent = "Ranked, most important first";
  $("rank-hint").textContent =
    `Tap items to add them to your top ${topN}. Use the arrows to reorder or × to remove. ` +
    "Pick your starting top " + topN + ", then start the conversation.";
  renderList();
  show("play-section");
}

// Starting the conversation locks in the initial ranking and gets the opening message.
$("rank-submit").addEventListener("click", async () => {
  busy = true;
  $("chat-area").hidden = false;
  renderList();
  const thinking = addThinking();
  try {
    const data = await post("/api/ranking", { ranking: picked });
    thinking.remove();
    started = true;
    busy = false;
    $("rank-submit").hidden = true;
    $("pool-details").open = false;  // keep the top 3 in view; reopen to change picks
    $("briefing").open = false;
    $("rank-hint").textContent = `You can change your top ${topN} at any time while you chat.`;
    addMessage("assistant", data.message);
    renderList();
    $("chat-input").focus();
  } catch (e) {
    thinking.remove();
    busy = false;
    $("chat-area").hidden = true;  // the server kept the stage, so they can try again
    renderList();
    alert(e.message);
  }
});

$("chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = $("chat-input").value.trim();
  if (!text || !started || picked.length !== topN) return;
  $("chat-input").value = "";
  addMessage("user", text);
  const bubble = $("chat-log").lastChild;
  busy = true;
  refreshChat();
  const thinking = addThinking();
  try {
    // The current top 3 goes with every message.
    const data = await post("/api/message", { message: text, ranking: picked });
    thinking.remove();
    addMessage("assistant", data.message);
    remaining = data.remaining;
    busy = false;
    refreshChat();
    if (remaining > 0 && picked.length === topN) $("chat-input").focus();
  } catch (err) {
    thinking.remove();
    bubble.remove();  // the server didn't record it
    $("chat-input").value = text;
    busy = false;
    refreshChat();
    alert(err.message);
  }
});

$("chat-done").addEventListener("click", async () => {
  if (!confirm(`Submit your final top ${topN} and continue to the survey? You won't be able to go back.`)) return;
  busy = true;
  refreshChat();
  try {
    const data = await post("/api/final", { ranking: picked });
    buildSurvey(data.survey, data.endpoints);
    show("survey-section");
    window.scrollTo(0, 0);
  } catch (e) {
    busy = false;
    refreshChat();
    alert(e.message);
  }
});

// One row per statement: 1-7 radio buttons with the endpoints labelled.
function buildSurvey(questions, endpoints) {
  const form = $("survey-form");
  form.innerHTML = "";
  questions.forEach((q, i) => {
    const set = document.createElement("fieldset");
    set.className = "likert";
    set.dataset.id = q.id;
    const legend = document.createElement("legend");
    legend.textContent = `${i + 1}. ${q.text}`;
    set.appendChild(legend);
    const row = document.createElement("div");
    row.className = "likert-row";
    for (let n = 1; n <= 7; n++) {
      const label = document.createElement("label");
      label.innerHTML = `<input type="radio" name="${q.id}" value="${n}"><span>${n}</span>`;
      row.appendChild(label);
    }
    set.appendChild(row);
    const ends = document.createElement("div");
    ends.className = "likert-ends";
    ends.innerHTML = `<span>${endpoints[0]}</span><span>${endpoints[1]}</span>`;
    set.appendChild(ends);
    form.appendChild(set);
  });
  $("survey-error").textContent = "";
}

function collectAnswers() {
  const answers = {};
  let firstMissing = null;
  document.querySelectorAll("#survey-form fieldset").forEach((set) => {
    const checked = set.querySelector("input:checked");
    if (checked) answers[set.dataset.id] = Number(checked.value);
    else if (!firstMissing) firstMissing = set;
  });
  return { answers, firstMissing };
}

// Tell the server what has been answered so far, in case the participant leaves.
// If they do, it saves those answers as an incomplete record (not counted).
let progressTimer = null;
function sendProgress() {
  clearTimeout(progressTimer);
  const { answers } = collectAnswers();
  fetch("/api/survey/progress", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId, answers }),
    keepalive: true,
  }).catch(() => {});
}
$("survey-form").addEventListener("change", () => {
  clearTimeout(progressTimer);
  progressTimer = setTimeout(sendProgress, 500);
});
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden" && !$("survey-section").hidden) sendProgress();
});

$("survey-submit").addEventListener("click", async () => {
  document.querySelectorAll("#survey-form fieldset").forEach((set) => set.classList.remove("missing"));
  const { answers } = collectAnswers();
  const unanswered = [...document.querySelectorAll("#survey-form fieldset")].filter((set) => !answers[set.dataset.id]);
  unanswered.forEach((set) => set.classList.add("missing"));
  if (unanswered.length) {
    $("survey-error").textContent = "Please answer every question.";
    unanswered[0].scrollIntoView({ block: "center" });
    return;
  }
  $("survey-error").textContent = "";
  clearTimeout(progressTimer);
  $("survey-submit").disabled = true;
  try {
    await post("/api/survey", { answers });
    show("done-section");
  } catch (e) {
    $("survey-submit").disabled = false;
    alert(e.message);
  }
});

$("consent-check").addEventListener("change", (e) => {
  $("consent-start").disabled = !e.target.checked;
});

$("consent-start").addEventListener("click", async () => {
  $("consent-start").disabled = true;
  try {
    await start();
  } catch (e) {
    $("consent-error").textContent = e.message === "Failed to fetch"
      ? "Could not reach the server. Please try again later."
      : e.message;
    $("consent-start").disabled = false;
  }
});
