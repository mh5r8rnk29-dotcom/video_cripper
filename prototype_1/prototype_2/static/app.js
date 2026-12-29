"use strict";
const $ = id => document.getElementById(id);
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", "/icons.svg#" + name);
  svg.append(use);
  return svg;
}
document.querySelectorAll("[data-icon]").forEach(el => el.replaceWith(icon(el.dataset.icon)));

let all = [], found = [], visible = [], selected = null;
let savedTab = false, busy = false, padding = 0.2, query = "";
let rendered = 0, searchVersion = 0, playVersion = 0, searchTimer, toastTimer;
const checked = new Set();
const video = $("video");
const main = document.querySelector("main");
let grid = false, activeThumb = null;
let from = 0, to = 0, playbackKey = "", frameId;
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

function notify(message, error = false, persistent = false) {
  clearTimeout(toastTimer);
  $("toast").textContent = message;
  $("toast").classList.toggle("error", error);
  $("toast").hidden = !message;
  if (!persistent) toastTimer = setTimeout(() => $("toast").hidden = true, error ? 8500 : 3500);
}
async function api(path, body) {
  const config = body === undefined ? {} : {
    method: "POST", headers: {"X-ClipNote": "1"},
    body: body instanceof File ? body : JSON.stringify(body)
  };
  const response = await fetch("/api/" + path, config);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "通信に失敗しました。");
  return result;
}
const report = error => notify(error.message || "通信に失敗しました。", true);
const number = n => n.toLocaleString("ja-JP");
function time(seconds, precise = false) {
  const cs = Math.max(0, Math.round(seconds * 100));
  const pad = value => String(value).padStart(2, "0");
  return pad(Math.floor(cs / 6000)) + ":" + pad(Math.floor(cs / 100) % 60)
    + (precise ? "." + pad(cs % 100) : "");
}

async function reload(keep = false) {
  const response = await api("library");
  all = response.items;
  padding = response.padding;
  $("savedCount").textContent = number(all.filter(s => s.saved).length);
  const filter = $("source").value;
  const sources = new Set(all.map(s => s.source));
  $("source").replaceChildren(new Option("すべての動画", ""));
  for (const file of sources) $("source").add(new Option(file, file));
  if (sources.has(filter)) $("source").value = filter;
  await runSearch(keep);
}
async function runSearch(keep = false) {
  const version = ++searchVersion;
  const value = $("query").value;
  const phrase = value.trim() ? value : "";
  const results = phrase ? (await api("library?q=" + encodeURIComponent(phrase))).items : all;
  if (version !== searchVersion) return;
  query = phrase;
  found = results;
  filterItems(keep);
}
function filterItems(keep = false) {
  // 一覧を作り直す前に、再生中の動画をカードから退避する。
  releasePlayer();
  const scrollTop = keep ? $("items").scrollTop : 0;
  const oldCount = keep ? rendered : 0;
  const source = $("source").value;
  $("filterText").textContent = source || "すべての動画";
  visible = found.filter(s => (!savedTab || s.saved) && (!source || s.source === source));
  $("heading").textContent = query ? "検索結果" : savedTab ? "作成済みクリップ" : "フレーズ一覧";
  $("count").textContent = number(visible.length) + " 件";
  if (keep) {
    const available = new Set(visible.filter(s => !s.saved).map(s => s.id));
    for (const id of checked) if (!available.has(id)) checked.delete(id);
  } else checked.clear();
  updateBatch();
  const target = keep && visible.find(s => s.id === selected?.id) || visible[0];
  $("items").replaceChildren();
  rendered = 0;
  if (!target) {
    const box = document.createElement("div");
    box.className = "empty";
    box.append(icon("search"), all.length ? savedTab && !query ? "作成済みのクリップがありません" :
      "該当するフレーズがありません" : "「動画を追加」から動画を解析してください");
    $("items").append(box);
  } else {
    const needed = Math.min(visible.length, Math.max(oldCount, visible.indexOf(target) + 1));
    do { appendRows(); } while (rendered < needed);
  }
  selectItem(target);
  if (grid) $("items").scrollTop = scrollTop;
}
function addText(el, text) {
  const pos = query ? text.indexOf(query) : -1;
  if (pos === -1) {
    el.textContent = text;
    return;
  }
  const mark = document.createElement("mark");
  mark.textContent = query;
  el.append(text.slice(0, pos), mark, text.slice(pos + query.length));
}

// 省略された部分だけを一定の速さで見せ、ポインターが離れたら先頭に戻す。
function enableHoverScroll(label) {
  const text = label.firstElementChild;
  let motion;
  label.onpointerenter = event => {
    if (!grid || event.pointerType === "touch") return;
    const distance = label.scrollWidth - label.clientWidth;
    if (distance <= 1) return;
    label.classList.add("scrolling");
    motion = text.animate(
      [{ transform: "translateX(0)" }, { transform: "translateX(-" + distance + "px)" }],
      { duration: Math.max(700, distance * 22), delay: 300, easing: "linear", fill: "forwards" }
    );
  };
  label.onpointerleave = label.onpointercancel = () => {
    motion?.cancel();
    label.classList.remove("scrolling");
  };
}

function cardAction(s) {
  const action = document.createElement(s.saved ? "a" : "button");
  action.className = "cardAction primary";
  action.title = s.saved ? "MP4をダウンロード" : "クリップを作成";
  action.setAttribute("aria-label", action.title + " ｜ " + s.text);
  action.append(icon(s.saved ? "download" : "cut"));
  if (s.saved) {
    action.href = "/download/" + s.id;
    action.download = s.name;
  } else {
    action.disabled = busy;
    action.onclick = () => startJob("export", [s.id]);
  }
  return action;
}

function appendRows() {
  const fragment = document.createDocumentFragment();
  const limit = Math.min(visible.length, rendered + 32);
  while (rendered < limit) {
    const s = visible[rendered++];
    const row = document.createElement("div");
    row.id = "row-" + s.id;
    row.className = "item";
    row.innerHTML = '<input type="checkbox"><button class="pick"><span class="thumb"><img alt="" loading="lazy"><span class="playHint"></span><time></time></span><span class="copy"><span class="words"><span></span></span><span class="source"></span></span></button>';
    const checkbox = row.querySelector("input");
    checkbox.setAttribute("aria-label", s.text + "を選択");
    checkbox.hidden = savedTab;
    checkbox.disabled = s.saved;
    checkbox.checked = checked.has(s.id);
    checkbox.onchange = () => {
      if (checkbox.checked) checked.add(s.id); else checked.delete(s.id);
      updateBatch();
    };
    row.querySelector("img").src = "/thumb/" + s.id;
    row.querySelector("time").textContent = time(s.start);
    const label = row.querySelector(".words");
    addText(label.firstElementChild, s.text);
    enableHoverScroll(label);
    row.querySelector(".source").textContent = s.source;
    row.querySelector(".playHint").append(icon("play"), icon("pause"));
    row.querySelector(".pick").setAttribute("aria-label", s.text + " ｜ " + s.source);
    row.querySelector(".source").title = s.source;
    const symbol = icon(s.saved ? "check" : "next");
    if (s.saved) {
      symbol.classList.add("done");
      symbol.setAttribute("title", "作成済み");
    }
    row.append(symbol, cardAction(s));
    row.querySelector(".pick").onclick = () => grid ? playCard(s) : selectItem(s);
    row.onclick = e => {
      if (!grid && (e.target === row || symbol.contains(e.target))) selectItem(s);
    };
    fragment.append(row);
  }
  $("items").append(fragment);
}
$("items").onscroll = () => {
  const box = $("items");
  if (box.scrollHeight - box.scrollTop - box.clientHeight < 300) appendRows();
};
function updateBatch() {
  $("batch").hidden = !checked.size;
  $("multi").textContent = number(checked.size) + "件を作成";
  $("multi").disabled = busy;
  $("all").checked = checked.size > 0 && checked.size === visible.filter(s => !s.saved).length;
  $("all").indeterminate = checked.size > 0 && !$("all").checked;
}
function selectAll(enabled) {
  checked.clear();
  for (const s of visible) {
    if (enabled && !s.saved) checked.add(s.id);
    const el = $("row-" + s.id);
    if (el) el.querySelector("input").checked = checked.has(s.id);
  }
  updateBatch();
}
$("all").onchange = () => selectAll($("all").checked);
$("reset").onclick = () => selectAll(false);
$("query").oninput = e => {
  $("clear").hidden = !e.target.value;
  ++searchVersion;
  clearTimeout(searchTimer);
  if (!e.isComposing) searchTimer = setTimeout(() => runSearch().catch(report), 160);
};
$("query").oncompositionend = () => $("query").oninput({target:$("query")});
$("clear").onclick = () => {
  $("query").value = "";
  $("clear").hidden = true;
  $("query").focus();
  runSearch().catch(report);
};
$("source").onchange = () => filterItems();
function changeTab(saved) {
  savedTab = saved;
  for (const el of [$("browse"), $("saved")]) {
    const active = (el === $("saved")) === savedTab;
    el.classList.toggle("active", active);
    el.setAttribute("aria-pressed", active);
  }
  $("query").value = "";
  $("clear").hidden = true;
  $("source").value = "";
  reload().catch(report);
}
$("browse").onclick = () => changeTab(false);
$("saved").onclick = () => changeTab(true);

function setView(useGrid) {
  if (grid === useGrid) return;
  const box = $("items");
  const inView = el => {
    if (!el) return false;
    const area = box.getBoundingClientRect(), rect = el.getBoundingClientRect();
    return rect.bottom > area.top && rect.top < area.bottom;
  };
  // 切り替え前に見ていた位置を優先する。
  const current = $("row-" + selected?.id);
  const anchor = inView(current) ? current : Array.from(box.children).find(inView);
  releasePlayer();
  grid = useGrid;
  main.classList.toggle("grid", grid);
  $("preview").hidden = grid;
  $("gridView").setAttribute("aria-pressed", grid);
  $("listView").setAttribute("aria-pressed", !grid);
  try { localStorage.setItem("clipnote.view", grid ? "grid" : "list"); } catch {}
  if (!grid) {
    const near = anchor && visible.find(s => "row-" + s.id === anchor.id);
    selectItem(near || selected);
  }
  if (anchor && !inView(anchor)) box.scrollTop += anchor.getBoundingClientRect().top - box.getBoundingClientRect().top;
}
$("gridView").onclick = () => setView(true);
$("listView").onclick = () => setView(false);

// 同時再生や全動画の先読みを避けるため、リストとグリッドで1個のvideoを共有する。
function releasePlayer() {
  cancelAnimationFrame(frameId);
  video.pause();
  if (!activeThumb) return;
  activeThumb.classList.remove("playing", "loaded");
  $("player").prepend(video);
  activeThumb = null;
}
function playCard(s) {
  if (selected !== s || !activeThumb || video.error) selectItem(s, true);
  togglePlay();
}
function selectItem(s, inline = false) {
  const version = ++playVersion;
  releasePlayer();
  $("row-" + selected?.id)?.classList.remove("current");
  selected = s;
  const index = visible.indexOf(s);
  $("prev").disabled = index < 1;
  $("next").disabled = index < 0 || index === visible.length - 1;
  $("detail").hidden = !s;
  $("blank").hidden = !!s;
  if (!s) return;
  while (rendered <= index) appendRows();
  const row = $("row-" + s.id);
  row.classList.add("current");
  if (grid && !inline) return;
  from = Math.max(0, s.start - padding);
  to = s.end + padding;
  if (inline) {
    activeThumb = row.querySelector(".thumb");
    activeThumb.style.setProperty("--played", "0%");
    activeThumb.prepend(video);
    loadVideo(s);
    return;
  }
  const box = $("items");
  const rect = row.getBoundingClientRect(), area = box.getBoundingClientRect();
  if (rect.top < area.top) box.scrollTop += rect.top - area.top;
  if (rect.bottom > area.bottom) box.scrollTop += rect.bottom - area.bottom;
  $("phrase").textContent = s.text;
  $("filename").textContent = savedTab ? s.name : s.source;
  $("filename").title = $("filename").textContent;
  $("create").hidden = s.saved;
  $("download").hidden = !s.saved;
  $("download").href = "/download/" + s.id;
  $("download").download = s.name;
  $("padding").textContent = "前後 " + padding + " 秒の余白";
  $("poster").src = "/poster/" + s.id;
  $("poster").hidden = false;
  $("mediaError").hidden = true;
  $("bigPlay").hidden = false;
  $("wave").replaceChildren();
  loadVideo(s);
  updateTime(0);
  fetch("/wave/" + s.id).then(r => r.json()).then(result => {
    if (version !== playVersion || !result.peaks) return;
    from = result.start;
    to = result.end;
    updateTime($("poster").hidden ? undefined : 0);
    drawWave(result.peaks);
  }).catch(() => {});
}
function loadVideo(s) {
  const sourceKey = savedTab ? "clip-" + s.id : "src-" + s.source;
  if (sourceKey !== playbackKey || video.error) {
    video.src = (savedTab ? "/clip/" : "/source/") + s.id;
    playbackKey = sourceKey;
  }
  if (video.readyState >= 1) {
    if (!savedTab) to = Math.min(to, video.duration);
    video.currentTime = savedTab ? 0 : from;
  }
}
function drawWave(peaks) {
  const bars = peaks.map((peak, i) => {
    const bar = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    const height = 2 + 45 * peak;
    for (const [key, value] of Object.entries({x:i*4+0.5,y:28-height/2,width:2.8,height,rx:1.3,fill:"#8869f6"}))
      bar.setAttribute(key, value);
    return bar;
  });
  $("wave").replaceChildren(...bars);
}
$("prev").onclick = () => selectItem(visible[visible.indexOf(selected) - 1]);
$("next").onclick = () => selectItem(visible[visible.indexOf(selected) + 1]);
video.onloadedmetadata = () => {
  if (!selected || (grid && !activeThumb)) return;
  if (!savedTab) to = Math.min(to, video.duration);
  video.currentTime = savedTab ? 0 : from;
  updateTime(0);
};
function updateTime(elapsed) {
  const duration = Math.max(0.001, to - from);
  const position = Math.min(duration, Math.max(0, elapsed ?? (video.currentTime - (savedTab ? 0 : from))));
  if (grid) {
    activeThumb?.style.setProperty("--played", 100 * position / duration + "%");
    return;
  }
  $("playTime").textContent = time(position) + "  /  " + time(duration, true);
  $("length").textContent = duration.toFixed(2) + " 秒";
  $("start").textContent = time(from, true);
  $("end").textContent = time(to, true);
  $("needle").style.left = "calc(" + 100 * position / duration + "% - 1px)";
  $("seek").value = 1000 * position / duration;
}
function stopAtEnd() {
  if (!video.paused && video.readyState >= 1 && video.currentTime >= (savedTab ? to - from : to)) {
    video.pause();
    updateTime(to - from);
  }
}
// タブが背景に回り描画が止まっても、区間の終わりで音声を止める。
video.ontimeupdate = stopAtEnd;
function trackPlay() {
  stopAtEnd();
  if (video.paused) return;
  updateTime();
  frameId = requestAnimationFrame(trackPlay);
}
function togglePlay() {
  if (!selected || video.error) return;
  if (!video.paused) return video.pause();
  const start = savedTab ? 0 : from;
  if (video.currentTime < start || video.currentTime >= start + to - from - 0.03) video.currentTime = start;
  video.play().catch(error => { if (error.name !== "AbortError") report(error); });
}
video.onplay = () => {
  cancelAnimationFrame(frameId);
  $("poster").hidden = $("bigPlay").hidden = true;
  $("play").replaceChildren(icon("pause"));
  trackPlay();
};
video.onplaying = () => activeThumb?.classList.add("loaded", "playing");
video.onpause = () => {
  if (!video.paused) return;
  cancelAnimationFrame(frameId);
  activeThumb?.classList.remove("playing");
  $("bigPlay").hidden = false;
  $("play").replaceChildren(icon("play"));
};
video.onerror = () => {
  if (grid) {
    if (activeThumb) notify("この動画を再生できません。元動画の場所と形式を確認してください。", true);
    return;
  }
  $("mediaError").hidden = false;
  $("bigPlay").hidden = true;
};
$("poster").onerror = () => $("poster").hidden = true;
$("player").onclick = e => { if (!e.target.closest(".controls")) togglePlay(); };
$("play").onclick = togglePlay;
$("sound").onclick = () => {
  video.muted = !video.muted;
  $("sound").replaceChildren(icon(video.muted ? "mute" : "sound"));
};
$("expand").onclick = () => {
  if (document.fullscreenElement) document.exitFullscreen();
  else $("player").requestFullscreen().catch(report);
};
$("seek").oninput = () => {
  const elapsed = (to - from) * $("seek").value / 1000;
  $("poster").hidden = true;
  video.currentTime = (savedTab ? 0 : from) + elapsed;
  updateTime(elapsed);
};
document.addEventListener("keydown", e => {
  if (e.isComposing || e.ctrlKey || e.metaKey || e.altKey || $("dialog").open ||
      /INPUT|SELECT|TEXTAREA/.test(e.target.tagName)) return;
  if (e.key === "/") { e.preventDefault(); $("query").focus(); }
  if (e.code === "Space" && e.target === document.body && selected) {
    e.preventDefault();
    if (grid) playCard(selected); else togglePlay();
  }
});

function setBusy(value) {
  busy = value;
  $("create").disabled = $("multi").disabled = $("add").disabled = busy;
  document.querySelectorAll("button.cardAction").forEach(button => button.disabled = busy);
}
async function monitor(job) {
  setBusy(true);
  try {
    while (job.running) {
      notify(job.message, false, true);
      await wait(700);
      job = await api("jobs");
    }
    await reload(true);
    notify(job.message + (job.errors.length ? " ／ " + job.errors[0] : ""), !!job.errors.length);
  } finally { setBusy(false); }
}
async function startJob(action, ids, files = []) {
  if (busy) return;
  if (ids?.length > 10 && !confirm(ids.length + "件をMP4に書き出しますか？")) return;
  setBusy(true);
  try {
    for (const file of files) {
      notify(file.name + " をコピー中…", false, true);
      await api("upload?name=" + encodeURIComponent(file.name), file);
    }
    await monitor(await api("jobs", {action, ids}));
  } catch (error) { report(error); }
  finally { setBusy(false); }
}
$("create").onclick = () => startJob("export", [selected.id]);
$("multi").onclick = () => startJob("export", [...checked]);
$("add").onclick = () => {
  $("files").value = "";
  $("files").onchange();
  $("dialog").showModal();
};
$("close").onclick = () => $("dialog").close();
$("files").onchange = () => {
  const files = $("files").files;
  $("upload").disabled = !files.length;
  $("fileLabel").textContent = files.length > 1 ? files.length + "本を選択中" : files[0]?.name || "動画ファイルを選択";
};
$("analyze").onclick = () => { $("dialog").close(); startJob("analyze"); };
$("upload").onclick = () => { $("dialog").close(); startJob("analyze", undefined, [...$("files").files]); };

async function init() {
  try { setView(localStorage.getItem("clipnote.view") === "grid"); } catch {}
  await reload();
  const job = await api("jobs");
  if (job.running) await monitor(job);
}
init().catch(report);
