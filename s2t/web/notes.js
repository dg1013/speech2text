// The notes page (s2t/notes_app.py): the list of notes, the one chosen, search, and changes followed as they are
// written. A note's address is #/<kind>/<id>. Every POLL ms the page asks whether anything changed, and whether the
// scribe asked for a note to be shown ("computer, open the shopping list note"); a hidden page asks again as soon as
// it is shown. A note's HTML comes from the server, with any HTML written in the note escaped there.
"use strict";

(() => {
  const APP = "s2t notes";
  const POLL = 1500;
  const KINDS = [["notebook", "Notebook"], ["journal", "Journal"], ["recording", "Recordings"],
                 ["transcript", "Transcripts"]];
  const LABEL = {notebook: "Note", journal: "Journal page", recording: "Recording", transcript: "Transcript"};
  const NOUNS = {notebook: ["note", "notes"], journal: ["journal page", "journal pages"],
                 recording: ["recording", "recordings"], transcript: ["transcript", "transcripts"]};
  const EMPTY = {
    notebook: "None yet. Say “computer, add to the shopping list: eggs”.",
    journal: "None yet. Say “computer, note: buy milk”.",
    recording: "None yet. Press Ctrl+Alt+F9 and talk.",
    transcript: "None yet. They are Markdown files in the folder that notebook: transcripts: names.",
  };
  const TIPS = [
    ["computer, note: buy milk", "a line in today's journal page"],
    ["computer, add to the shopping list: eggs", "a line in that note, made the first time it is named"],
    ["computer, take notes on the Frostline meeting", "… “computer, end the note”: what you say in between"],
    ["computer, open the shopping list note", "turns this page to it"],
  ];

  const list = document.getElementById("list");
  const view = document.getElementById("view");
  const search = document.getElementById("search");
  const status = document.getElementById("status");
  const s = {items: [], folders: {}, version: null, seq: null, note: null, query: "", results: null, live: null,
             timer: null};

  async function api(path) {
    const response = await fetch(path, {cache: "no-store"});
    if (!response.ok) throw Object.assign(new Error(response.statusText), {status: response.status});
    return response.json();
  }

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  const href = (n) => `#/${n.kind}/${encodeURIComponent(n.id).replace(/%2F/g, "/")}`;
  const same = (a, b) => a && b && a.kind === b.kind && a.id === b.id;
  const noteUrl = (n) => `/api/note?kind=${n.kind}&id=${encodeURIComponent(n.id)}`;
  const words = (n) => (n === 1 ? "1 word" : `${n.toLocaleString()} words`);
  const kinds = () => KINDS.filter(([kind]) => kind !== "transcript" || s.folders.transcript);  // if a folder is set

  function route() {
    const m = location.hash.match(/^#\/(notebook|journal|recording|transcript)\/(.+)$/);
    return m ? {kind: m[1], id: decodeURIComponent(m[2])} : null;
  }

  function when(seconds) {
    const d = new Date(seconds * 1000);
    const now = new Date();
    const ago = (now - d) / 1000;
    if (ago < 45) return "just now";
    if (ago < 3600) return `${Math.round(ago / 60)} min ago`;
    const time = d.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
    const day = new Date(now);
    day.setHours(0, 0, 0, 0);
    if (d >= day) return `today ${time}`;
    day.setDate(day.getDate() - 1);
    if (d >= day) return `yesterday ${time}`;
    if (ago < 180 * 86400) return d.toLocaleDateString([], {weekday: "short", day: "numeric", month: "short"});
    return d.toLocaleDateString([], {day: "numeric", month: "short", year: "numeric"});
  }

  function setLive(ok) {
    if (s.live === ok) return;
    s.live = ok;
    status.classList.toggle("live", ok);
    status.textContent = ok ? "Live" : "Offline";
    status.title = ok ? "Changes show as they are written"
                      : "The notes server isn't answering: say “computer, open my notes” or use the s2t notes shortcut";
  }

  // --- the list ---

  async function loadList() {
    const data = await api("/api/notes");
    s.items = data.items;
    s.folders = data.folders;
    s.version = data.version;
    renderList();
  }

  function row(item, current, snippet) {
    const a = el("a", "item");
    a.href = href(item);
    if (same(item, current)) {
      a.classList.add("current");
      a.setAttribute("aria-current", "page");
    }
    a.append(el("span", "title", item.title), el("span", "meta", `${when(item.changed)} · ${words(item.words)}`));
    if (snippet) {
      const p = el("span", "snippet");
      p.innerHTML = snippet;  // escaped by the server, with <mark> around the words searched for
      a.append(p);
    } else if (item.preview) {
      a.append(el("span", "preview", item.preview));
    }
    return a;
  }

  function renderList() {
    const top = list.scrollTop;
    const current = route();
    list.replaceChildren();
    if (s.results) {
      const head = el("h2", "results-head");
      const n = s.results.length;
      head.append(el("span", null, n ? `${n} note${n === 1 ? "" : "s"} with “${s.query}”` : `No note has “${s.query}”`));
      list.append(head);
      for (const item of s.results) list.append(row(item, current, item.snippet));
    } else {
      for (const [kind, name] of kinds()) {
        const items = s.items.filter((i) => i.kind === kind);
        const group = el("section", "group");
        const h = el("h2");
        h.append(el("span", null, name), el("span", null, String(items.length)));
        group.append(h);
        if (!items.length) group.append(el("p", "empty", EMPTY[kind]));
        for (const item of items) group.append(row(item, current));
        list.append(group);
      }
    }
    list.scrollTop = top;
  }

  // --- the view ---

  function renderHome() {
    s.note = null;
    document.title = `Notes · ${APP}`;
    const home = el("div", "home");
    home.append(el("h1", null, "Your notes"));
    home.append(el("p", "counts", kinds().map(([kind]) => {
      const n = s.items.filter((i) => i.kind === kind).length;
      return `${n} ${NOUNS[kind][n === 1 ? 0 : 1]}`;
    }).join(" · ")));
    const latest = [...s.items].sort((a, b) => b.changed - a.changed).slice(0, 6);
    if (latest.length) {
      home.append(el("h2", null, "Latest"));
      const cards = el("div", "cards");
      for (const item of latest) {
        const card = el("a", "card");
        card.href = href(item);
        card.append(el("span", "kind", LABEL[item.kind]), el("span", "title", item.title),
                    el("span", "meta", `${when(item.changed)} · ${words(item.words)}`));
        if (item.preview) card.append(el("span", "preview", item.preview));
        cards.append(card);
      }
      home.append(cards);
    }
    home.append(el("h2", null, "Add to them by voice"));
    const tips = el("ul", "tips");
    for (const [say, what] of TIPS) {
      const li = el("li");
      li.append(el("q", null, say), ` ${what}`);
      tips.append(li);
    }
    home.append(tips);
    if (Object.keys(s.folders).length) {
      home.append(el("h2", null, "Where they are"));
      const folders = el("div", "folders");
      for (const [kind, name] of kinds()) {
        const line = el("div", null, `${name}: `);
        line.append(el("code", null, s.folders[kind]));
        folders.append(line);
      }
      home.append(folders);
    }
    view.replaceChildren(home);
    view.scrollTop = 0;
  }

  function times(root) {  // the time a list entry starts with ("14:05 Bought milk"), set apart
    for (const li of root.querySelectorAll("li")) {
      const first = li.firstChild;
      const m = first && first.nodeType === Node.TEXT_NODE && first.nodeValue.match(/^(\d\d:\d\d)\s/);
      if (m) {
        first.nodeValue = first.nodeValue.slice(m[0].length);
        li.prepend(el("span", "time", m[1]), " ");
      }
    }
  }

  function highlight(root, query) {  // the words searched for, marked in the note; the first mark, or null
    const terms = query.toLowerCase().split(/\s+/).filter(Boolean)
      .map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).sort((a, b) => b.length - a.length);
    if (!terms.length) return null;
    const pattern = new RegExp(terms.join("|"), "gi");
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    let first = null;
    for (const node of nodes) {
      const text = node.nodeValue;
      pattern.lastIndex = 0;
      if (!pattern.test(text)) continue;
      pattern.lastIndex = 0;
      const pieces = document.createDocumentFragment();
      let last = 0;
      let m;
      while ((m = pattern.exec(text))) {
        const mark = el("mark", null, m[0]);
        first = first || mark;
        pieces.append(text.slice(last, m.index), mark);
        last = m.index + m[0].length;
      }
      pieces.append(text.slice(last));
      node.replaceWith(pieces);
    }
    return first;
  }

  function flash(button, text) {
    const was = button.textContent;
    button.textContent = text;
    setTimeout(() => { button.textContent = was; }, 1500);
  }

  function renderNote(note, update) {
    const atEnd = update && view.scrollTop + view.clientHeight >= view.scrollHeight - 80;
    const keep = view.scrollTop;
    s.note = note;
    document.title = `${note.title} · ${APP}`;
    const article = el("article", "note");
    const head = el("header");
    head.append(el("div", "kind", LABEL[note.kind]), el("h1", null, note.title));
    const meta = el("div", "meta");
    meta.append(el("span", null, `Changed ${when(note.changed)}`), el("span", null, words(note.words)),
                el("code", null, note.path));
    head.append(meta);
    const tools = el("div", "tools");
    const copy = el("button", null, "Copy text");
    copy.type = "button";
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(note.text);
        flash(copy, "Copied");
      } catch {
        flash(copy, "Couldn't copy");
      }
    });
    tools.append(copy);
    const body = el("div", "body");
    body.innerHTML = note.html;  // markdown-it's HTML, with any HTML in the note escaped (s2t/notes_app.py)
    times(body);
    article.append(head, tools, body);
    view.replaceChildren(article);
    const mark = s.query ? highlight(body, s.query) : null;
    if (atEnd) view.scrollTop = view.scrollHeight;  // following a note as it grows
    else if (update) view.scrollTop = keep;
    else if (mark) mark.scrollIntoView({block: "center"});
    else view.scrollTop = 0;
  }

  async function show() {
    const r = route();
    if (!r) {
      renderHome();
    } else {
      try {
        renderNote(await api(noteUrl(r)), false);
      } catch (e) {
        s.note = null;
        document.title = `Notes · ${APP}`;
        view.replaceChildren(el("p", "missing", e.status === 404 ? "That note isn't there (any more)."
                                                                 : "Couldn't load that note."));
      }
    }
    renderList();
  }

  // --- search ---

  let typing = null;
  async function runSearch() {
    const q = search.value.trim();
    s.query = q;
    if (!q) {
      s.results = null;
      renderList();
      if (s.note) renderNote(s.note, true);  // its marks gone
      return;
    }
    const data = await api(`/api/search?q=${encodeURIComponent(q)}`);
    if (search.value.trim() !== q) return;  // typed on meanwhile
    s.results = data.results;
    renderList();
    if (s.note) renderNote(s.note, true);  // the words marked in the note on screen too
  }

  search.addEventListener("input", () => {
    clearTimeout(typing);
    typing = setTimeout(() => runSearch().catch(() => setLive(false)), 200);
  });
  search.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      search.value = "";
      runSearch();
      search.blur();
    } else if (e.key === "Enter" && s.results && s.results.length) {
      if (!same(s.results[0], s.note)) {
        location.hash = href(s.results[0]);
      } else {
        const mark = view.querySelector(".body mark");  // the note on screen: to its first match
        if (mark) mark.scrollIntoView({block: "center"});
      }
    }
  });
  document.addEventListener("keydown", (e) => {
    const typingSomewhere = ["INPUT", "TEXTAREA"].includes(document.activeElement.tagName);
    if (e.key === "/" && !typingSomewhere && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      search.focus();
      search.select();
    }
  });

  // --- following changes ---

  async function poll() {
    clearTimeout(s.timer);
    try {
      const state = await api("/api/state");
      const wasOffline = s.live === false;
      setLive(true);
      if (s.seq === null) {
        s.seq = state.show.seq;  // what was asked before this page opened isn't for it
      } else if (state.show.seq > s.seq) {
        s.seq = state.show.seq;
        if (location.hash !== href(state.show)) location.hash = href(state.show);
      }
      if (state.version !== s.version || wasOffline) {
        const before = s.note;
        await loadList();
        if (s.results) await runSearch();
        if (wasOffline) {
          await show();
        } else if (before) {
          const item = s.items.find((i) => same(i, before));
          if (item && item.changed !== before.changed) {
            const note = await api(noteUrl(before));
            if (same(s.note, note)) renderNote(note, true);
          } else if (!item) {
            await show();  // removed
          }
        } else if (!route()) {
          renderHome();
        }
      }
    } catch {
      setLive(false);
    }
    s.timer = setTimeout(poll, POLL);
  }

  window.addEventListener("hashchange", show);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
  setInterval(() => { if (!document.hidden) renderList(); }, 60000);  // "3 min ago" moves on

  (async () => {
    try {
      await loadList();
      setLive(true);
      await show();
    } catch {
      setLive(false);
      view.replaceChildren(el("p", "missing", "The notes server isn't answering. Say “computer, open my notes”, " +
                                              "or use the s2t notes shortcut on the Desktop."));
    }
    poll();
  })();
})();
