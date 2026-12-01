let sessionId = null;
let items = [];
let picked = [];         // chosen item ids, most important first
let topN = 3;            // how many items to pick (set by the server)
let ranking = "initial"; // which ranking the list is currently collecting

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
  for (const id of ["consent-section", "rank-section", "chat-section", "survey-section", "done-section"]) {
    $(id).hidden = id !== section;
  }
}

function renderList() {
  const list = $("picked-list");
  list.innerHTML = "";
  for (let i = 0; i < topN; i++) {
    const li = document.createElement("li");
    const id = picked[i];
    if (id === undefined) {
      li.className = "empty";
      li.innerHTML = `<strong>${i + 1}.</strong><span class="name">Click an item below to add it</span>`;
    } else {
      li.innerHTML = `<strong>${i + 1}.</strong><span class="name">${names[id]}</span>
        <span class="arrows"><button data-d="-1" title="Move up">&uarr;</button>
        <button data-d="1" title="Move down">&darr;</button>
        <button data-remove title="Remove">&times;</button></span>`;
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
    btn.disabled = full;
    btn.addEventListener("click", () => {
      picked.push(it.id);
      renderList();
    });
    li.appendChild(btn);
    pool.appendChild(li);
  });

  $("rank-submit").disabled = picked.length !== topN;
}

function move(from, to) {
  if (to < 0 || to >= picked.length || from === to) return;
  picked.splice(to, 0, picked.splice(from, 1)[0]);
  renderList();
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

function setBusy(busy) {
  $("chat-input").disabled = busy;
  $("chat-form").querySelector("button").disabled = busy;
  $("chat-done").disabled = busy;
}

async function start() {
  const data = await post("/api/start", {});
  sessionId = data.session_id;
  items = data.items;
  items.forEach((it) => (names[it.id] = it.name));
  topN = data.top_n;
  picked = [];
  $("scenario").textContent = data.scenario;
  setRemaining(data.max_messages);
  $("rank-title").textContent = `Your top ${topN}`;
  $("picked-title").textContent = "Ranked, most important first";
  $("rank-hint").textContent =
    `Click items to add them to your top ${topN}. Use the arrows to reorder or \u00d7 to remove.`;
  $("rank-submit").textContent = "Submit ranking";
  renderList();
  show("rank-section");
}

$("rank-submit").addEventListener("click", async () => {
  try {
    if (ranking === "initial") {
      // Go to the chat right away; the opening message arrives when ready.
      show("chat-section");
      setBusy(true);
      const thinking = addThinking();
      try {
        const data = await post("/api/ranking", { ranking: picked });
        thinking.remove();
        addMessage("assistant", data.message);
        setBusy(false);
        $("chat-input").focus();
      } catch (e) {
        thinking.remove();
        setBusy(false);
        show("rank-section");  // the server kept the stage, so they can resubmit
        throw e;
      }
    } else {
      const data = await post("/api/final", { ranking: picked });
      buildSurvey(data.survey, data.endpoints);
      show("survey-section");
    }
  } catch (e) { alert(e.message); }
});

$("chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = $("chat-input").value.trim();
  if (!text) return;
  $("chat-input").value = "";
  addMessage("user", text);
  const bubble = $("chat-log").lastChild;
  setBusy(true);
  const thinking = addThinking();
  try {
    const data = await post("/api/message", { message: text });
    thinking.remove();
    addMessage("assistant", data.message);
    setBusy(false);
    setRemaining(data.remaining);
    if (data.remaining > 0) $("chat-input").focus();
  } catch (err) {
    thinking.remove();
    bubble.remove();  // the server didn't record it
    $("chat-input").value = text;
    setBusy(false);
    alert(err.message);
  }
});

function setRemaining(n) {
  $("chat-remaining").textContent = n > 0
    ? `${n} message${n === 1 ? "" : "s"} left`
    : "Message limit reached. Please re-rank below.";
  $("chat-input").disabled = n <= 0;
  $("chat-form").querySelector("button").disabled = n <= 0;
}

$("chat-done").addEventListener("click", () => {
  ranking = "final";
  $("briefing").open = false;
  $("rank-title").textContent = `Final top ${topN}: change anything you like`;
  $("rank-submit").textContent = "Submit final ranking";
  show("rank-section");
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

$("survey-submit").addEventListener("click", async () => {
  const answers = {};
  let firstMissing = null;
  document.querySelectorAll("#survey-form fieldset").forEach((set) => {
    const checked = set.querySelector("input:checked");
    set.classList.toggle("missing", !checked);
    if (checked) answers[set.dataset.id] = Number(checked.value);
    else if (!firstMissing) firstMissing = set;
  });
  if (firstMissing) {
    $("survey-error").textContent = "Please answer every question.";
    firstMissing.scrollIntoView({ block: "center" });
    return;
  }
  $("survey-error").textContent = "";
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
