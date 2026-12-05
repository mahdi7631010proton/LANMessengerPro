/* SoftRose Messenger - desktop UI logic */
(function () {
  "use strict";

  var BROADCAST = "broadcast";
  var I18N = window.I18N || {};
  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  var state = {
    me: null,
    settings: {},
    peers: [],
    last: {},
    unread: {},
    messages: {},
    index: {},
    transfers: {},
    typing: {},
    active: null,
    query: "",
    results: null,
    lang: "fa",
    theme: "dark",
    connected: false,
    editing: null,
    editDraft: null
  };

  /* ------------------------------------------------------------------ helpers */

  function t(key, vars) {
    var dict = I18N[state.lang] || {};
    var text = dict[key] || (I18N.fa && I18N.fa[key]) || key;
    if (vars) {
      Object.keys(vars).forEach(function (k) {
        text = text.replace("{" + k + "}", String(vars[k]));
      });
    }
    return text;
  }

  function locale() {
    return state.lang === "fa" ? "fa-IR" : "en-US";
  }

  function nf(value) {
    try {
      return new Intl.NumberFormat(locale()).format(value);
    } catch (err) {
      return String(value);
    }
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function svgIcon(name) {
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "icon");
    var use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "#i-" + name);
    svg.appendChild(use);
    return svg;
  }

  function hashOf(value) {
    var hash = 0;
    var text = String(value || "softrose");
    for (var i = 0; i < text.length; i += 1) {
      hash = (hash * 31 + text.charCodeAt(i)) | 0;
    }
    return Math.abs(hash);
  }

  function initials(name) {
    var parts = String(name || "?").trim().split(" ").filter(Boolean);
    if (!parts.length) return "?";
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
  }

  function avatarNode(id, name, extra) {
    var node = el("div", "avatar" + (extra ? " " + extra : ""));
    var hue = hashOf(id || name) % 360;
    node.style.setProperty("--h", String(hue));
    node.style.setProperty("--h2", String((hue + 28) % 360));
    node.textContent = initials(name);
    return node;
  }

  function fmtTime(ts) {
    try {
      return new Intl.DateTimeFormat(locale(), { hour: "2-digit", minute: "2-digit" }).format(new Date(ts * 1000));
    } catch (err) {
      return "";
    }
  }

  function fmtDay(ts) {
    var date = new Date(ts * 1000);
    var now = new Date();
    var opts = { weekday: "long", day: "numeric", month: "long" };
    if (date.getFullYear() !== now.getFullYear()) opts.year = "numeric";
    try {
      return new Intl.DateTimeFormat(locale(), opts).format(date);
    } catch (err) {
      return date.toDateString();
    }
  }

  function dayKey(ts) {
    var date = new Date(ts * 1000);
    return date.getFullYear() + "-" + date.getMonth() + "-" + date.getDate();
  }

  function relTime(ts) {
    var date = new Date(ts * 1000);
    var now = new Date();
    if (dayKey(ts) === dayKey(now.getTime() / 1000)) return fmtTime(ts);
    var yesterday = new Date(now.getTime() - 86400000);
    if (dayKey(ts) === dayKey(yesterday.getTime() / 1000)) return t("yesterday");
    try {
      return new Intl.DateTimeFormat(locale(), { day: "numeric", month: "short" }).format(date);
    } catch (err) {
      return "";
    }
  }

  function fmtSize(bytes) {
    var value = Number(bytes) || 0;
    if (value < 1024) return nf(value) + " " + t("unitB");
    var units = ["unitKB", "unitMB", "unitGB", "unitTB"];
    var index = -1;
    do {
      value = value / 1024;
      index += 1;
    } while (value >= 1024 && index < units.length - 1);
    var shown = value >= 10 ? Math.round(value) : Number(value.toFixed(1));
    return nf(shown) + " " + t(units[index]);
  }

  function peerById(id) {
    for (var i = 0; i < state.peers.length; i += 1) {
      if (state.peers[i].id === id) return state.peers[i];
    }
    return null;
  }

  function statusKey(peer) {
    if (!peer) return "offline";
    if (!peer.online) return "offline";
    return peer.status || "online";
  }

  function statusText(peer) {
    var key = statusKey(peer);
    return t(key);
  }

  function api(path, options) {
    var opts = options || {};
    if (opts.body && typeof opts.body !== "string") opts.body = JSON.stringify(opts.body);
    opts.credentials = "same-origin";
    opts.headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
    return fetch(path, opts).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok || data.ok === false) {
          throw new Error(data.error || res.status + "");
        }
        return data;
      });
    });
  }

  function toast(title, text, extraClass) {
    var box = $("#toasts");
    var node = el("div", "toast" + (extraClass ? " " + extraClass : ""));
    node.appendChild(el("div", "toast-icon", "•"));
    var body = el("div", "toast-body");
    body.appendChild(el("strong", "", title));
    if (text) body.appendChild(el("span", "", text));
    node.appendChild(body);
    box.appendChild(node);
    setTimeout(function () {
      node.style.opacity = "0";
      node.style.transition = "opacity .25s ease";
      setTimeout(function () { node.remove(); }, 260);
    }, 4200);
  }

  var audioCtx = null;
  function beep() {
    try {
      if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      var osc = audioCtx.createOscillator();
      var gain = audioCtx.createGain();
      osc.type = "sine";
      osc.frequency.value = 880;
      gain.gain.setValueAtTime(0.0001, audioCtx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.09, audioCtx.currentTime + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, audioCtx.currentTime + 0.28);
      osc.connect(gain).connect(audioCtx.destination);
      osc.start();
      osc.stop(audioCtx.currentTime + 0.3);
    } catch (err) { /* audio is optional */ }
  }

  /* Notification tones are real WAV files, chosen in Settings. */
  var SOUND_FILES = {
    "1": "notify-1.wav",
    "2": "notify-2.wav",
    "3": "notify-3.wav",
    "5": "notify-5.wav",
    "6": "notify-6.wav"
  };
  var soundPlayers = {};

  function soundPlayer(id) {
    if (!SOUND_FILES[id]) id = "1";
    var player = soundPlayers[id];
    if (!player) {
      player = new Audio("/static/sounds/" + SOUND_FILES[id]);
      player.preload = "auto";
      player.volume = 0.9;
      soundPlayers[id] = player;
    }
    return player;
  }

  function playSoundId(id) {
    try {
      var player = soundPlayer(String(id || "1"));
      try { player.currentTime = 0; } catch (err) { /* not loaded yet */ }
      var played = player.play();
      if (played && played.catch) played.catch(function () { beep(); });
    } catch (err) {
      beep();
    }
  }

  /* ------------------------------------------------------------------ rendering */

  function convItems() {
    var items = [];
    items.push({
      id: BROADCAST,
      name: t("broadcastTitle"),
      broadcast: true,
      online: state.peers.some(function (p) { return p.online; }),
      last: state.last[BROADCAST] || null,
      unread: state.unread[BROADCAST] || 0
    });
    var peers = state.peers.slice();
    var known = {};
    peers.forEach(function (p) { known[p.id] = true; });
    Object.keys(state.last).forEach(function (conv) {
      if (conv === BROADCAST || known[conv]) return;
      var last = state.last[conv] || {};
      peers.push({ id: conv, name: last.from_name || "?", online: false, status: "offline" });
      known[conv] = true;
    });
    peers.sort(function (a, b) {
      var la = (state.last[a.id] || {}).ts || 0;
      var lb = (state.last[b.id] || {}).ts || 0;
      if (a.online !== b.online) return a.online ? -1 : 1;
      if (lb !== la) return lb - la;
      return String(a.name).localeCompare(String(b.name), "fa");
    });
    peers.forEach(function (peer) {
      items.push({
        id: peer.id,
        name: peer.name,
        online: peer.online,
        status: peer.status,
        last: state.last[peer.id] || null,
        unread: state.unread[peer.id] || 0
      });
    });
    return items;
  }

  function previewText(item) {
    var last = item.last;
    if (!last) {
      if (item.broadcast) return t("broadcastSub");
      return item.online ? t("online") : t("offline");
    }
    var body = last.text || "";
    if (last.kind === "file") body = "📎 " + body;
    if (last.kind === "folder") body = "📁 " + body;
    var prefix = last.direction === "out" ? t("you") + ": " : "";
    return prefix + "\u2068" + body + "\u2069";
  }

  function renderList() {
    var list = $("#conv-list");
    list.innerHTML = "";
    var items = convItems();
    if (state.results !== null) {
      items = state.results.map(function (msg) {
        var peer = peerById(msg.conv);
        return {
          id: msg.conv,
          conv: msg.conv,
          name: peer ? peer.name : (msg.from_name || "?"),
          online: peer ? peer.online : false,
          last: msg,
          unread: 0,
          result: msg
        };
      });
    } else if (state.query) {
      var needle = state.query.toLowerCase();
      items = items.filter(function (item) {
        return item.name.toLowerCase().indexOf(needle) >= 0 ||
          previewText(item).toLowerCase().indexOf(needle) >= 0;
      });
    }

    if (!items.length) {
      var empty = el("div", "conv-empty", state.results !== null ? t("noResults") : t("noPeers"));
      list.appendChild(empty);
      return;
    }

    items.forEach(function (item) {
      var node = el("div", "conv-item" + (state.active === item.id && !state.results ? " active" : ""));
      node.dataset.conv = item.id;
      node.tabIndex = 0;
      node.setAttribute("role", "option");

      var avatarWrap = el("div", "conv-avatar");
      var avatar = avatarNode(item.id, item.name);
      if (item.broadcast) {
        avatar.textContent = "";
        avatar.appendChild(svgIcon("mega"));
      }
      avatarWrap.appendChild(avatar);
      var presence = el("span", "presence");
      var key = item.broadcast ? (item.online ? "ok" : "offline") : (item.online ? (item.status === "away" ? "away" : item.status === "busy" ? "busy" : "ok") : "offline");
      presence.className = "presence dot--" + key;
      avatarWrap.appendChild(presence);
      node.appendChild(avatarWrap);

      var main = el("div", "conv-main");
      var top = el("div", "conv-top");
      top.appendChild(el("strong", "", item.name));
      if (item.last) top.appendChild(el("span", "conv-time", relTime(item.last.ts)));
      main.appendChild(top);
      var preview = el("div", "conv-preview", previewText(item));
      if (item.result) {
        preview.textContent = fmtTime(item.ts) + " · " + (item.text || "");
      }
      main.appendChild(preview);
      node.appendChild(main);

      if (item.unread > 0) {
        node.appendChild(el("div", "badge", nf(Math.min(99, item.unread))));
      }

      node.addEventListener("click", function () {
        if (item.result) {
          var result = item.result;
          state.results = null;
          state.query = "";
          $("#search").value = "";
          openConv(result.conv, result.id);
          return;
        }
        openConv(item.id);
      });
      node.addEventListener("keydown", function (event) {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          node.click();
        }
      });
      list.appendChild(node);
    });
  }

  function renderHeader() {
    var conv = state.active;
    if (!conv) return;
    var nameEl = $("#peer-name");
    var subEl = $("#peer-sub");
    var holder = $("#peer-avatar");
    holder.innerHTML = "";
    if (conv === BROADCAST) {
      var avatar = el("div", "avatar");
      avatar.style.setProperty("--h", "345");
      avatar.style.setProperty("--h2", "330");
      avatar.appendChild(svgIcon("mega"));
      holder.appendChild(avatar);
      nameEl.textContent = t("broadcastTitle");
      var online = state.peers.filter(function (p) { return p.online; }).length;
      subEl.textContent = t("broadcastSub") + " · " + t("onlineCount", { n: nf(online) });
      return;
    }
    var peer = peerById(conv);
    var last = state.last[conv] || {};
    var displayName = peer ? peer.name : (last.from_name || "?");
    holder.appendChild(avatarNode(conv, displayName));
    nameEl.textContent = displayName;
    var parts = [statusText(peer)];
    if (peer && peer.message) parts.push(peer.message);
    subEl.textContent = parts.join(" · ");
  }

  function appendLinks(container, text) {
    container.textContent = "";
    var tokens = String(text || "").split(" ");
    tokens.forEach(function (token, index) {
      if (index) container.appendChild(document.createTextNode(" "));
      if (/^https?:\/\/\S+$/i.test(token)) {
        var link = el("a", "", token);
        link.href = token;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        container.appendChild(link);
      } else {
        container.appendChild(document.createTextNode(token));
      }
    });
  }

  function tickNode(msgState) {
    if (msgState === "pending" || msgState === "queued") {
      var pending = el("span", "tick tick--muted", "··");
      pending.title = t(msgState === "queued" ? "stateQueued" : "statePending");
      return pending;
    }
    if (msgState === "failed" || msgState === "declined") {
      return el("span", "tick tick--err", t("stateFailed"));
    }
    // One tick: the message left this device. Two ticks: the peer opened it.
    var read = msgState === "read";
    var wrap = el("span", "tick" + (read ? " tick--read" : ""));
    wrap.appendChild(svgIcon(read ? "checks" : "check"));
    wrap.title = t(read ? "stateRead" : msgState === "sent" ? "stateSent" : "stateDelivered");
    return wrap;
  }

  function fileIconName(msg) {
    var name = ((msg.meta || {}).name || msg.text || "").toLowerCase();
    if (/\.(png|jpe?g|gif|webp|bmp|svg)$/.test(name)) return "image";
    return "file";
  }

  function fileStatusLine(transfer, msg) {
    var size = fmtSize((transfer && transfer.size) || (msg.meta || {}).size || 0);
    if (!transfer) return size;
    var total = Number(transfer.size) || 0;
    var pct = total ? Math.min(100, Math.round((Number(transfer.progress) || 0) / total * 100)) : 0;
    if (transfer.state === "offering" || transfer.state === "waiting") return size + " · " + t("fileWaiting");
    if (transfer.state === "active") {
      return size + " · " + (transfer.dir === "in" ? t("fileDownloading") : t("fileSending")) + " " + nf(pct) + "%";
    }
    if (transfer.state === "done") return size + " · " + t(transfer.dir === "in" ? "fileReceived" : "fileSent");
    if (transfer.state === "declined") return size + " · " + t("stateDeclined");
    if (transfer.state === "failed") return size + " · " + t("stateFailed");
    return size;
  }

  function folderTransfers(msg) {
    var list = [];
    Object.keys(state.transfers).forEach(function (tid) {
      var transfer = state.transfers[tid];
      if (transfer && transfer.messageId === msg.id) list.push(transfer);
    });
    return list;
  }

  function folderStats(msg) {
    var meta = msg.meta || {};
    var list = folderTransfers(msg);
    var stats = {
      list: list,
      count: Number(meta.count) || list.length,
      size: Number(meta.size) || 0,
      done: 0,
      offered: 0,
      failed: 0,
      active: null,
      progress: 0,
      totalBytes: 0
    };
    list.forEach(function (transfer) {
      stats.totalBytes += Number(transfer.size) || 0;
      stats.progress += Number(transfer.progress) || 0;
      if (transfer.state === "done") stats.done += 1;
      if (transfer.state === "offered") stats.offered += 1;
      if (transfer.state === "failed" || transfer.state === "declined") stats.failed += 1;
      if ((transfer.state === "active" || transfer.state === "waiting" ||
           transfer.state === "offering") && !stats.active) {
        stats.active = transfer;
      }
    });
    if (!stats.size) stats.size = stats.totalBytes;
    return stats;
  }

  function folderPercent(msg) {
    var stats = folderStats(msg);
    var total = stats.size || stats.totalBytes;
    if (!total) return stats.count ? Math.round(stats.done / stats.count * 100) : 0;
    return Math.min(100, Math.round(stats.progress / total * 100));
  }

  function folderSignature(msg) {
    var stats = folderStats(msg);
    var states = stats.list.map(function (transfer) { return transfer.state; }).sort().join(",");
    return states + "|" + ((msg.meta || {}).path ? "1" : "0");
  }

  function folderStatusLine(msg) {
    var stats = folderStats(msg);
    var meta = msg.meta || {};
    var line = t("folderFiles", { n: nf(stats.count) }) + " · " + fmtSize(stats.size);
    if (!msg.direction || msg.direction === "in") {
      if (meta.path) return line + " · " + t("fileReceived");
      if (stats.offered) return line + " · " + t("fileWaiting");
    }
    if (stats.active) {
      var verb = stats.active.dir === "in" ? "fileDownloading" : "fileSending";
      return line + " · " + t(verb) + " " + nf(folderPercent(msg)) + "%";
    }
    if (stats.failed && !stats.done) {
      var first = stats.list.filter(function (transfer) {
        return transfer.state === "failed" || transfer.state === "declined";
      })[0];
      return line + " · " + t(first && first.state === "declined" ? "stateDeclined" : "stateFailed");
    }
    if (msg.direction === "out" && stats.done && stats.done >= stats.count) {
      return line + " · " + t("fileSent");
    }
    if (msg.direction === "in" && stats.done && stats.done >= stats.count) {
      return line + " · " + t("fileReceived");
    }
    return line;
  }

  function folderActions(msg, stats) {
    var actions = el("div", "file-actions");
    if (msg.direction !== "out" && stats.offered) {
      var accept = el("button", "mini-btn primary", t("fileAccept"));
      accept.dataset.action = "folder-accept";
      accept.dataset.id = msg.id;
      var decline = el("button", "mini-btn", t("fileDecline"));
      decline.dataset.action = "folder-decline";
      decline.dataset.id = msg.id;
      actions.appendChild(accept);
      actions.appendChild(decline);
    } else if (msg.direction !== "out" && (msg.meta || {}).path) {
      var open = el("button", "mini-btn", t("fileOpen"));
      open.dataset.action = "open";
      open.dataset.id = msg.id;
      var reveal = el("button", "mini-btn", t("fileReveal"));
      reveal.dataset.action = "reveal";
      reveal.dataset.id = msg.id;
      actions.appendChild(open);
      actions.appendChild(reveal);
    }
    return actions;
  }

  function editNode(msg) {
    var wrap = el("div", "bubble-body bubble-edit");
    var area = el("textarea", "edit-input");
    area.value = state.editDraft === null ? (msg.text || "") : state.editDraft;
    area.rows = 2;
    var grow = function () {
      area.style.height = "auto";
      area.style.height = Math.min(180, Math.max(44, area.scrollHeight)) + "px";
    };
    area.addEventListener("input", function () {
      state.editDraft = area.value;
      grow();
    });
    area.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        saveEdit(msg.id, area.value);
      } else if (event.key === "Escape") {
        event.preventDefault();
        cancelEdit();
      }
    });
    wrap.appendChild(area);
    var actions = el("div", "edit-actions");
    var cancel = el("button", "mini-btn", t("cancel"));
    cancel.type = "button";
    cancel.addEventListener("click", cancelEdit);
    var save = el("button", "mini-btn primary", t("editSave"));
    save.type = "button";
    save.addEventListener("click", function () { saveEdit(msg.id, area.value); });
    actions.appendChild(cancel);
    actions.appendChild(save);
    wrap.appendChild(actions);
    setTimeout(function () {
      grow();
      area.focus();
      area.setSelectionRange(area.value.length, area.value.length);
    }, 0);
    return wrap;
  }

  function messageNode(msg) {
    var mine = msg.direction === "out";
    var node = el("div", "bubble " + (mine ? "out" : "in"));
    node.dataset.id = msg.id;
    var transfer = null;
    var tid = (msg.meta || {}).tid;
    if (tid) transfer = state.transfers[tid] || msg.transfer || null;
    var editing = state.editing === msg.id;
    node.dataset.tstate = transfer ? transfer.state : "";

    if (msg.broadcast && !mine) {
      var sender = el("div", "sender", msg.from_name || "");
      node.appendChild(sender);
    }

    if (msg.kind === "folder" && (msg.meta || {}).group) {
      var fmeta = msg.meta || {};
      var stats = folderStats(msg);
      var fcard = el("div", "file-card folder-card");
      var ficon = el("div", "file-icon");
      ficon.appendChild(svgIcon("folder"));
      fcard.appendChild(ficon);
      var finfo = el("div", "file-info");
      finfo.appendChild(el("div", "file-name", fmeta.name || msg.text || t("folderLabel")));
      finfo.appendChild(el("div", "file-size", folderStatusLine(msg)));
      if (mine && msg.broadcast && fmeta.to_name) {
        finfo.appendChild(el("div", "file-to", t("fileTo", { name: fmeta.to_name })));
      }
      var fbar = el("div", "progress");
      var ffill = el("i");
      ffill.style.width = folderPercent(msg) + "%";
      fbar.appendChild(ffill);
      finfo.appendChild(fbar);
      fcard.appendChild(finfo);
      node.appendChild(fcard);
      var faction = folderActions(msg, stats);
      if (faction.children.length) node.appendChild(faction);
      node.dataset.fsig = folderSignature(msg);
    } else if (msg.kind === "file" && tid) {
      var card = el("div", "file-card");
      var iconBox = el("div", "file-icon");
      iconBox.appendChild(svgIcon(fileIconName(msg)));
      card.appendChild(iconBox);
      var info = el("div", "file-info");
      var metaInfo = msg.meta || {};
      info.appendChild(el("div", "file-name", metaInfo.name || msg.text || "file"));
      if (metaInfo.rel && metaInfo.rel !== metaInfo.name) {
        info.appendChild(el("div", "file-rel", metaInfo.rel));
      }
      info.appendChild(el("div", "file-size", fileStatusLine(transfer, msg)));
      if (mine && msg.broadcast && (msg.meta || {}).to_name) {
        info.appendChild(el("div", "file-to", t("fileTo", { name: msg.meta.to_name })));
      }
      var total = transfer ? Number(transfer.size) || 0 : Number((msg.meta || {}).size) || 0;
      var progress = transfer ? Number(transfer.progress) || 0 : (msg.state === "delivered" ? total : 0);
      var pct = total ? Math.min(100, Math.round(progress / total * 100)) : 0;
      var bar = el("div", "progress");
      var fill = el("i");
      fill.style.width = pct + "%";
      bar.appendChild(fill);
      info.appendChild(bar);
      card.appendChild(info);
      node.appendChild(card);

      var actions = el("div", "file-actions");
      if (!mine && transfer && transfer.state === "offered") {
        var accept = el("button", "mini-btn primary", t("fileAccept"));
        accept.dataset.action = "accept";
        accept.dataset.tid = tid;
        var decline = el("button", "mini-btn", t("fileDecline"));
        decline.dataset.action = "decline";
        decline.dataset.tid = tid;
        actions.appendChild(accept);
        actions.appendChild(decline);
      } else if (transfer && transfer.state === "done" && !mine && (msg.meta || {}).path) {
        var open = el("button", "mini-btn", t("fileOpen"));
        open.dataset.action = "open";
        open.dataset.id = msg.id;
        var reveal = el("button", "mini-btn", t("fileReveal"));
        reveal.dataset.action = "reveal";
        reveal.dataset.id = msg.id;
        actions.appendChild(open);
        actions.appendChild(reveal);
      }
      if (actions.children.length) node.appendChild(actions);
    } else if (editing) {
      node.appendChild(editNode(msg));
    } else {
      var body = el("div", "bubble-body");
      appendLinks(body, msg.text);
      node.appendChild(body);
    }

    var meta = el("div", "bubble-meta");
    if (mine && msg.kind === "text" && !editing) {
      var edit = el("button", "edit-btn");
      edit.type = "button";
      edit.dataset.action = "edit";
      edit.dataset.id = msg.id;
      edit.title = t("edit");
      edit.setAttribute("aria-label", t("edit"));
      edit.appendChild(svgIcon("pencil"));
      meta.appendChild(edit);
    }
    meta.appendChild(el("span", "", fmtTime(msg.ts)));
    if (msg.edited_at) meta.appendChild(el("span", "edited", t("edited")));
    if (mine) meta.appendChild(tickNode(msg.state));
    node.appendChild(meta);
    return node;
  }

  function startEdit(id) {
    var msg = state.index[id];
    if (!msg || msg.direction !== "out" || msg.kind !== "text") return;
    state.editing = id;
    state.editDraft = msg.text || "";
    renderMessages();
  }

  function cancelEdit() {
    if (!state.editing) return;
    state.editing = null;
    state.editDraft = null;
    renderMessages();
  }

  function saveEdit(id, value) {
    var text = String(value || "").trim();
    if (!text) {
      toast(t("edit"), t("editEmpty"), "err");
      return;
    }
    var original = state.index[id] ? state.index[id].text : "";
    if (text === original) {
      cancelEdit();
      return;
    }
    api("/api/edit", { method: "POST", body: { id: id, text: text } })
      .then(function (data) {
        state.editing = null;
        state.editDraft = null;
        if (data.message) {
          onMeta(data.message);
          renderList();
        } else {
          renderMessages();
        }
      })
      .catch(function () {
        toast(t("edit"), t("editFailed"), "err");
      });
  }

  function emptyConversation() {
    if (state.active === BROADCAST) {
      var wrap = el("div", "conv-empty broadcast-empty");
      var art = el("div", "empty-art empty-art--sm");
      art.appendChild(svgIcon("mega"));
      wrap.appendChild(art);
      wrap.appendChild(el("strong", "empty-title", t("broadcastEmptyTitle")));
      wrap.appendChild(el("p", "empty-copy", t("broadcastEmpty")));
      return wrap;
    }
    return el("div", "conv-empty", t("emptyChat"));
  }

  function renderMessages() {
    if (!state.active) return;
    var box = $("#messages");
    box.innerHTML = "";
    var list = state.messages[state.active] || [];
    if (!list.length) {
      box.appendChild(emptyConversation());
      return;
    }
    var lastDay = "";
    list.forEach(function (msg) {
      var key = dayKey(msg.ts);
      if (key !== lastDay) {
        box.appendChild(el("div", "day-divider", fmtDay(msg.ts)));
        lastDay = key;
      }
      box.appendChild(messageNode(msg));
    });
    scrollToBottom();
  }

  function scrollToBottom() {
    var box = $("#messages");
    box.scrollTop = box.scrollHeight;
  }

  function isNearBottom() {
    var box = $("#messages");
    return box.scrollHeight - box.scrollTop - box.clientHeight < 140;
  }

  function updateTitle() {
    var total = 0;
    Object.keys(state.unread).forEach(function (key) { total += Number(state.unread[key]) || 0; });
    document.title = (total ? "(" + nf(total) + ") " : "") + "SoftRose Messenger";
  }

  function updateNetInfo() {
    var online = state.peers.filter(function (p) { return p.online; }).length;
    $("#online-count").textContent = nf(online);
    var port = state.me ? state.me.port : 0;
    $("#net-text").textContent = state.connected
      ? t("netLine", { port: nf(port), n: nf(online) })
      : t("noConnection");
    var dot = $("#net-info .dot");
    if (dot) dot.className = "dot " + (state.connected ? "dot--ok" : "dot--offline");
  }

  /* ------------------------------------------------------------------ events */

  function mergeMessages(conv, incoming) {
    var existing = state.messages[conv] || [];
    var index = {};
    existing.forEach(function (msg) { index[msg.id] = msg; });
    incoming.forEach(function (msg) { index[msg.id] = msg; });
    var list = Object.keys(index).map(function (key) { return index[key]; });
    list.sort(function (a, b) { return a.ts - b.ts; });
    state.messages[conv] = list;
    list.forEach(function (msg) { state.index[msg.id] = msg; });
    return list;
  }

  function onMessage(msg) {
    var known = state.index[msg.id];
    if (known) return;
    state.index[msg.id] = msg;
    state.last[msg.conv] = msg;
    if (msg.kind === "file" && (msg.meta || {}).tid) {
      var transfer = state.transfers[msg.meta.tid];
      if (transfer) {
        transfer.messageId = msg.id;
        msg.transfer = transfer;
      }
    }
    if (!state.messages[msg.conv]) state.messages[msg.conv] = [];
    state.messages[msg.conv].push(msg);

    if (state.active === msg.conv) {
      var box = $("#messages");
      var placeholder = box.querySelector(".conv-empty");
      if (placeholder) placeholder.remove();
      var stick = isNearBottom();
      box.appendChild(messageNode(msg));
      if (stick || msg.direction === "out") scrollToBottom();
      if (msg.direction === "in") markRead(msg.conv, true);
    } else if (msg.direction === "in") {
      state.unread[msg.conv] = (state.unread[msg.conv] || 0) + 1;
      notifyMessage(msg);
    }
    renderList();
    renderHeader();
    updateTitle();
  }

  function notifyMessage(msg) {
    var peer = peerById(msg.conv);
    var name = peer ? peer.name : (msg.from_name || "SoftRose");
    var body = msg.text;
    if (msg.kind === "file") body = "📎 " + ((msg.meta || {}).name || msg.text);
    if (msg.kind === "folder") body = "📁 " + ((msg.meta || {}).name || msg.text);
    toast(name, body);
  }

  function patchMessage(msgId) {
    var node = $('.bubble[data-id="' + msgId + '"]');
    if (!node) return;
    var msg = state.index[msgId];
    if (!msg) return;
    node.replaceWith(messageNode(msg));
  }

  function onMessageEdit(message) {
    onMeta(message);
    renderList();
  }

  function onMessageState(ids, value) {
    ids.forEach(function (id) {
      var msg = state.index[id];
      if (!msg) return;
      msg.state = value;
      patchMessage(id);
    });
    renderList();
  }

  function onTransfer(transfer) {
    state.transfers[transfer.tid] = transfer;
    var msgId = transfer.messageId;
    if (!msgId) return;
    var msg = state.index[msgId];
    if (msg && msg.kind === "folder") {
      var fnode = $('.bubble[data-id="' + msgId + '"]');
      if (!fnode) return;
      if (fnode.dataset.fsig !== folderSignature(msg)) {
        fnode.replaceWith(messageNode(msg));
        return;
      }
      var fbar = fnode.querySelector(".progress > i");
      if (fbar) fbar.style.width = folderPercent(msg) + "%";
      var fline = fnode.querySelector(".file-size");
      if (fline) fline.textContent = folderStatusLine(msg);
      return;
    }
    if (msg) {
      msg.transfer = transfer;
      var node = $('.bubble[data-id="' + msgId + '"]');
      if (!node) return;
      if (node.dataset.tstate !== transfer.state) {
        node.replaceWith(messageNode(msg));
        return;
      }
      var bar = node.querySelector(".progress > i");
      var total = Number(transfer.size) || 0;
      if (bar && total) bar.style.width = Math.min(100, Math.round((Number(transfer.progress) || 0) / total * 100)) + "%";
      var sizeEl = node.querySelector(".file-size");
      if (sizeEl) sizeEl.textContent = fileStatusLine(transfer, msg);
      if (transfer.state === "done" && transfer.dir === "in") {
        var actions = node.querySelector(".file-actions");
        if (actions && !actions.children.length) {
          var open = el("button", "mini-btn", t("fileOpen"));
          open.dataset.action = "open";
          open.dataset.id = msgId;
          var reveal = el("button", "mini-btn", t("fileReveal"));
          reveal.dataset.action = "reveal";
          reveal.dataset.id = msgId;
          actions.appendChild(open);
          actions.appendChild(reveal);
        }
      }
    }
  }

  function onMeta(message) {
    state.index[message.id] = message;
    var conv = message.conv;
    if (state.messages[conv]) {
      state.messages[conv] = state.messages[conv].map(function (item) {
        return item.id === message.id ? message : item;
      });
    }
    state.last[conv] = Object.assign({}, state.last[conv] || {}, message);
    if (state.active === conv) patchMessage(message.id);
  }

  function onTyping(peerId, on) {
    if (on) state.typing[peerId] = Date.now();
    else delete state.typing[peerId];
    updateTyping();
  }

  var typingTimer = null;
  function updateTyping() {
    var line = $("#typing-line");
    if (!line) return;
    var peerId = state.active;
    var stamp = peerId ? state.typing[peerId] : 0;
    if (!stamp || Date.now() - stamp > 4200) {
      line.hidden = true;
      return;
    }
    var peer = peerById(peerId);
    $("#typing-text").textContent = (peer ? peer.name : "") + " " + t("typing");
    line.hidden = false;
    clearTimeout(typingTimer);
    typingTimer = setTimeout(updateTyping, 1000);
  }

  function onPeers(peers) {
    state.peers = peers || [];
    renderList();
    renderHeader();
    updateNetInfo();
  }

  function onPeerRenamed(data) {
    var oldId = data && data.oldId;
    var newId = data && data.newId;
    if (!oldId || !newId || oldId === newId) return;
    if (state.messages[oldId]) {
      var moved = state.messages[oldId] || [];
      var merged = {};
      (state.messages[newId] || []).forEach(function (msg) { merged[msg.id] = msg; });
      moved.forEach(function (msg) { merged[msg.id] = msg; });
      state.messages[newId] = Object.keys(merged).map(function (id) { return merged[id]; })
        .sort(function (a, b) { return a.ts - b.ts; });
      delete state.messages[oldId];
    }
    if (state.last[oldId]) {
      state.last[newId] = Object.assign({}, state.last[oldId], { conv: newId });
      delete state.last[oldId];
    }
    if (Object.prototype.hasOwnProperty.call(state.unread, oldId)) {
      state.unread[newId] = state.unread[oldId];
      delete state.unread[oldId];
    }
    if (Object.prototype.hasOwnProperty.call(state.typing, oldId)) {
      state.typing[newId] = state.typing[oldId];
      delete state.typing[oldId];
    }
    Object.keys(state.index).forEach(function (id) {
      var msg = state.index[id];
      if (msg.conv === oldId) msg.conv = newId;
      if (msg.from_id === oldId) msg.from_id = newId;
    });
    Object.keys(state.transfers).forEach(function (tid) {
      var transfer = state.transfers[tid];
      if (transfer && transfer.peerId === oldId) transfer.peerId = newId;
    });
    if (state.active === oldId) state.active = newId;
    renderList();
    renderHeader();
    renderMessages();
    updateTitle();
  }

  function handleEvent(event) {
    if (!event || !event.type) return;
    if (event.type === "peers") onPeers(event.peers);
    else if (event.type === "peer-renamed") onPeerRenamed(event);
    else if (event.type === "message") onMessage(event.message);
    else if (event.type === "message-state") onMessageState(event.ids || [], event.state);
    else if (event.type === "message-edit") onMessageEdit(event.message);
    else if (event.type === "read") {
      (event.ids || []).forEach(function (id) {
        if (state.index[id]) state.index[id].read = true;
      });
    } else if (event.type === "typing") onTyping(event.peerId, event.on);
    else if (event.type === "transfer") onTransfer(event.transfer);
    else if (event.type === "message-meta") onMeta(event.message);
    else if (event.type === "settings") applySettings(event.settings);
  }

  function connect() {
    var source = new EventSource("/api/events");
    source.onopen = function () {
      state.connected = true;
      updateNetInfo();
    };
    source.onerror = function () {
      state.connected = false;
      updateNetInfo();
    };
    source.onmessage = function (event) {
      var data;
      try { data = JSON.parse(event.data); } catch (err) { return; }
      handleEvent(data);
    };
  }

  /* ------------------------------------------------------------------ actions */

  function openConv(conv, targetId) {
    state.active = conv;
    state.messages[conv] = state.messages[conv] || [];
    $("#empty-state").hidden = true;
    $("#chat-shell").hidden = false;
    document.querySelector(".app").classList.add("chat-open");
    renderList();
    renderHeader();
    updateComposerPlaceholder();
    var history = api("/api/history?conv=" + encodeURIComponent(conv) + "&limit=120");
    history.then(function (data) {
      mergeMessages(conv, data.messages || []);
      renderMessages();
      markRead(conv);
      if (targetId) {
        var target = $('.bubble[data-id="' + targetId + '"]');
        if (target) target.scrollIntoView({ block: "center" });
      }
      var input = $("#input");
      if (input) input.focus();
    }).catch(function (err) {
      toast(t("stateFailed"), String(err.message || err), "err");
    });
  }

  var readSent = {};
  function markRead(conv, force) {
    if (!conv || conv === BROADCAST) return;
    var changed = !!state.unread[conv];
    var now = Date.now();
    // A message that arrives right after a previous receipt must still be
    // acknowledged, otherwise the sender never gets the second tick.
    if (!force && !changed && now - (readSent[conv] || 0) < 1500) return;
    readSent[conv] = now;
    state.unread[conv] = 0;
    api("/api/read", { method: "POST", body: { conv: conv } }).catch(function () {});
    renderList();
    updateTitle();
  }

  function sendMessage() {
    var input = $("#input");
    var text = input.value.trim();
    if (!text || !state.active) return;
    if (state.active === BROADCAST && !state.peers.some(function (p) { return p.online; })) {
      toast(t("broadcastTitle"), t("broadcastOffline"), "err");
      return;
    }
    input.value = "";
    autoGrow();
    api("/api/send", {
      method: "POST",
      body: { conv: state.active, text: text, broadcast: state.active === BROADCAST }
    }).catch(function (err) {
      toast(t("stateFailed"), String(err.message || err), "err");
    });
  }

  function autoGrow() {
    var input = $("#input");
    input.style.height = "auto";
    input.style.height = Math.min(148, input.scrollHeight) + "px";
  }

  /* Uploads run three at a time so a dropped folder with many files does not
     open hundreds of sockets at once. One toast shows the overall progress. */
  var uploads = { queue: [], active: 0, total: 0, done: 0, toast: null, label: null };

  function uploadFile(file) {
    uploadBatch([{ file: file, rel: "" }]);
  }

  function uploadBatch(items) {
    if (!items.length) return;
    if (!state.active) {
      toast(t("attach"), t("selectChatFirst"), "err");
      return;
    }
    if (state.active === BROADCAST && !state.peers.some(function (p) { return p.online; })) {
      toast(t("broadcastTitle"), t("broadcastOffline"), "err");
      return;
    }
    // Every dropped folder goes as ONE item: one message, one accept button,
    // one folder on the other side. Loose files stay separate messages.
    var buckets = {};
    var order = [];
    items.forEach(function (item) {
      var rel = String(item.rel || "");
      var key = rel ? rel.split("/")[0] : "";
      if (!buckets[key]) {
        buckets[key] = [];
        order.push(key);
      }
      buckets[key].push(item);
    });
    order.forEach(function (key) {
      var list = buckets[key];
      if (!key) {
        list.forEach(function (item) {
          uploads.queue.push({ file: item.file, rel: "", root: "", group: "", folder: "" });
        });
        return;
      }
      var total = 0;
      list.forEach(function (item) { total += Number(item.file.size) || 0; });
      var group = "f" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
      list.forEach(function (item) {
        uploads.queue.push({
          file: item.file,
          rel: item.rel || item.file.name,
          root: key,
          group: group,
          folder: key,
          count: list.length,
          total: total
        });
      });
    });
    uploads.total += items.length;
    updateUploadToast();
    pumpUploads();
  }

  function updateUploadToast() {
    if (!uploads.toast) {
      uploads.toast = el("div", "toast");
      var body = el("div", "toast-body");
      body.appendChild(el("strong", "", t("fileUploading")));
      uploads.label = el("span", "", "");
      body.appendChild(uploads.label);
      uploads.toast.appendChild(body);
      $("#toasts").appendChild(uploads.toast);
    }
    uploads.label.textContent = nf(uploads.done) + " / " + nf(uploads.total);
  }

  function pumpUploads() {
    while (uploads.active < 3 && uploads.queue.length) startUpload(uploads.queue.shift());
    if (!uploads.active && !uploads.queue.length && uploads.toast) {
      uploads.toast.remove();
      uploads.toast = null;
      uploads.label = null;
      uploads.total = 0;
      uploads.done = 0;
    }
  }

  function startUpload(item) {
    var conv = state.active;
    uploads.active += 1;
    var xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/upload?peerId=" + encodeURIComponent(conv));
    xhr.setRequestHeader("X-File-Name", encodeURIComponent(item.file.name));
    if (item.rel) xhr.setRequestHeader("X-File-Rel", encodeURIComponent(item.rel));
    if (item.group) {
      xhr.setRequestHeader("X-File-Group", encodeURIComponent(item.group));
      xhr.setRequestHeader("X-File-Root", encodeURIComponent(item.root || ""));
      if (item.folder) {
        xhr.setRequestHeader("X-File-Folder", encodeURIComponent(item.folder));
        xhr.setRequestHeader("X-File-Count", String(item.count || 0));
        xhr.setRequestHeader("X-File-Total", String(item.total || 0));
      }
    }
    xhr.upload.onprogress = function (event) {
      if (!event.lengthComputable || !uploads.label) return;
      var pct = Math.round((event.loaded / event.total) * 100);
      uploads.label.textContent = nf(uploads.done) + " / " + nf(uploads.total) + " · " + pct + "%";
    };
    var finish = function (error) {
      uploads.active -= 1;
      uploads.done += 1;
      if (error) toast(t("stateFailed"), error + " · " + (item.rel || item.file.name), "err");
      updateUploadToast();
      pumpUploads();
    };
    xhr.onload = function () {
      var error = "";
      if (xhr.status >= 400) {
        try { error = JSON.parse(xhr.responseText).error || String(xhr.status); } catch (err) { error = String(xhr.status); }
      }
      finish(error);
    };
    xhr.onerror = function () { finish("upload-failed"); };
    xhr.send(item.file);
  }

  function setStatus(nextStatus) {
    api("/api/settings", { method: "POST", body: { patch: { status: nextStatus } } })
      .then(function (data) {
        applySettings(data.settings);
      })
      .catch(function () {});
  }

  /* ------------------------------------------------------------------ settings */

  function refreshMe() {
    if (!state.me) return;
    $("#me-name").textContent = state.me.name;
    var chip = $("#btn-status");
    var status = state.settings.status || "online";
    chip.querySelector(".dot").className = "dot dot--" + (status === "away" ? "away" : status === "busy" ? "busy" : status === "invisible" ? "offline" : "ok");
    $("#me-status-text").textContent = statusText({ online: true, status: status }) +
      (state.settings.status_message ? " · " + state.settings.status_message : "");
    var holder = $("#me-avatar");
    var hue = hashOf(state.me.id || state.me.name) % 360;
    holder.style.setProperty("--h", String(hue));
    holder.style.setProperty("--h2", String((hue + 28) % 360));
    holder.textContent = initials(state.me.name);
  }

  function updateComposerPlaceholder() {
    var input = $("#input");
    if (!input) return;
    input.placeholder = state.active === BROADCAST ? t("broadcastPlaceholder") : t("messagePlaceholder");
  }

  function applyI18n() {
    document.documentElement.lang = state.lang;
    document.documentElement.dir = state.lang === "fa" ? "rtl" : "ltr";
    $$("[data-i18n]").forEach(function (node) {
      var key = node.dataset.i18n;
      var text = t(key);
      if (text !== key) node.textContent = text;
    });
    $$("[data-i18n-placeholder]").forEach(function (node) {
      node.placeholder = t(node.dataset.i18nPlaceholder);
    });
    $$("[data-i18n-title]").forEach(function (node) {
      node.title = t(node.dataset.i18nTitle);
    });
    var title = $("#empty-title");
    if (title) title.textContent = t("welcomeTitle");
    var copy = $("#empty-copy");
    if (copy) copy.textContent = t("welcomeCopy");
    updateComposerPlaceholder();
    var hints = $("#empty-hints");
    if (hints) {
      hints.innerHTML = "";
      ["hint1", "hint2", "hint3"].forEach(function (key) {
        var chip = el("span", "hint-chip");
        chip.appendChild(svgIcon("wifi"));
        chip.appendChild(el("span", "", t(key)));
        hints.appendChild(chip);
      });
    }
  }

  function applyTheme() {
    document.documentElement.dataset.theme = state.theme;
  }

  function applySettings(settings) {
    if (!settings) return;
    state.settings = settings;
    soundPlayer(String(settings.notify_sound || "1"));
    state.lang = settings.lang || "fa";
    state.theme = settings.theme || "dark";
    if (settings.display_name && state.me) state.me.name = settings.display_name;
    applyTheme();
    applyI18n();
    refreshMe();
    renderList();
    renderHeader();
    renderMessages();
    updateNetInfo();
    updateTitle();
  }

  function previewSound() {
    playSoundId(String($("#f-sound-tone").value || "1"));
  }

  function openSettings() {
    var settings = state.settings;
    $("#f-name").value = settings.display_name || "";
    $("#f-message").value = settings.status_message || "";
    $("#f-status").value = settings.status || "online";
    $("#f-lang").value = settings.lang || "fa";
    $("#f-theme").value = settings.theme || "dark";
    $("#f-channel").value = settings.channel || "default";
    $("#f-tcp-port").value = settings.tcp_port || 45900;
    $("#f-discovery-port").value = settings.discovery_port || 45911;
    $("#f-discovery").checked = !!settings.discovery;
    $("#f-auto-accept").checked = !!settings.auto_accept_files;
    $("#f-download-dir").value = settings.download_dir || "";
    $("#f-notify").checked = !!settings.notify;
    $("#f-sound").checked = !!settings.sound;
    var tone = String(settings.notify_sound || "1");
    if (!SOUND_FILES[tone]) tone = "1";
    $("#f-sound-tone").value = tone;
    $("#f-hide-offline").checked = !!settings.hide_offline;
    $("#f-autostart").checked = !!settings.start_with_windows;
    $("#about-version").textContent = t("versionLine", { v: state.me ? state.me.version : "" });
    $("#about-network").textContent = t("netLine", {
      port: nf(settings.active_port || (state.me ? state.me.port : 0)),
      n: nf(state.peers.filter(function (p) { return p.online; }).length)
    });
    renderNetStats();
    $("#settings-modal").hidden = false;
    setTimeout(function () { $("#f-name").focus(); }, 40);
  }

  /* The folder picker is part of the page. A native Windows dialog opened from
     the local server could end up behind the chat window, where the user never
     sees it. */

  var browse = { path: "", parent: "", busy: false };

  function folderErrorText(err) {
    var code = String((err && err.message) || err || "");
    if (code.indexOf("folder-denied") >= 0) return t("folderDenied");
    if (code.indexOf("not-a-folder") >= 0) return t("notAFolder");
    return code;
  }

  function folderItem(entry, isDrive) {
    var row = el("button", "folder-item" + (isDrive ? " folder-item--drive" : ""));
    row.type = "button";
    row.setAttribute("role", "option");
    row.appendChild(svgIcon("folder"));
    row.appendChild(el("span", "folder-item-name", entry.name));
    row.addEventListener("click", function () { loadFolder(entry.path); });
    return row;
  }

  function loadFolder(path) {
    if (browse.busy) return;
    browse.busy = true;
    var list = $("#folder-list");
    list.innerHTML = "";
    list.appendChild(el("div", "folder-empty", t("loading")));
    api("/api/browse?path=" + encodeURIComponent(path || ""))
      .then(function (data) {
        browse.busy = false;
        browse.path = data.path;
        browse.parent = data.parent;
        $("#folder-path").value = data.path;
        $("#btn-folder-up").disabled = !data.parent;
        list.innerHTML = "";
        (data.drives || []).forEach(function (drive) {
          list.appendChild(folderItem(drive, true));
        });
        if ((data.drives || []).length && (data.dirs || []).length) {
          list.appendChild(el("div", "folder-sep"));
        }
        (data.dirs || []).forEach(function (dir) { list.appendChild(folderItem(dir, false)); });
        if (!(data.dirs || []).length) list.appendChild(el("div", "folder-empty", t("folderEmpty")));
        list.scrollTop = 0;
      })
      .catch(function (err) {
        browse.busy = false;
        list.innerHTML = "";
        list.appendChild(el("div", "folder-empty", folderErrorText(err)));
      });
  }

  function openFolderPicker() {
    $("#folder-modal").hidden = false;
    $("#folder-new-name").value = "";
    var start = ($("#f-download-dir").value || "").trim() ||
      (state.settings && state.settings.download_dir) || "";
    loadFolder(start);
  }

  function closeFolderPicker() {
    $("#folder-modal").hidden = true;
  }

  function folderUp() {
    if (browse.parent) loadFolder(browse.parent);
  }

  function createFolder() {
    var name = ($("#folder-new-name").value || "").trim();
    if (!name) {
      $("#folder-new-name").focus();
      return;
    }
    api("/api/mkdir", { method: "POST", body: { path: browse.path, name: name } })
      .then(function (data) {
        $("#folder-new-name").value = "";
        loadFolder(data.path);
      })
      .catch(function (err) {
        toast(t("newFolder"), folderErrorText(err), "err");
      });
  }

  function chooseFolder() {
    if (!browse.path) return;
    // Only fill the field: the new folder is stored with "save", like every
    // other setting, so "cancel" keeps its meaning.
    $("#f-download-dir").value = browse.path;
    closeFolderPicker();
  }

  function pickDownloadFolder() {
    openFolderPicker();
  }

  function openDownloadFolder() {
    var path = $("#f-download-dir").value.trim();
    if (!path) return;
    if (path !== (state.settings.download_dir || "")) {
      toast(t("downloadDir"), t("saveFirst"), "err");
      return;
    }
    api("/api/open", { method: "POST", body: { path: path } }).catch(function (err) {
      toast(t("stateFailed"), String(err.message || err), "err");
    });
  }

  function renderNetStats() {
    var box = $("#net-stats");
    if (!box) return;
    echoStats(box);
  }

  function echoStats(box) {
    box.innerHTML = "";
    var settings = state.settings || {};
    var rows = [
      [t("tcpPort"), nf(state.me ? state.me.port : settings.active_port || 0)],
      [t("channel"), settings.channel || "default"],
      [t("discoveryEnabled"), settings.discovery ? "✓" : "—"],
      [t("online"), nf(state.peers.filter(function (p) { return p.online; }).length)]
    ];
    rows.forEach(function (row) {
      var line = el("div");
      line.appendChild(el("span", "", row[0]));
      line.appendChild(el("b", "", row[1]));
      box.appendChild(line);
    });
  }

  function saveSettings() {
    var patch = {
      display_name: $("#f-name").value.trim(),
      status_message: $("#f-message").value.trim(),
      status: $("#f-status").value,
      lang: $("#f-lang").value,
      theme: $("#f-theme").value,
      channel: $("#f-channel").value.trim() || "default",
      tcp_port: parseInt($("#f-tcp-port").value, 10) || 45900,
      discovery_port: parseInt($("#f-discovery-port").value, 10) || 45911,
      discovery: $("#f-discovery").checked,
      auto_accept_files: $("#f-auto-accept").checked,
      download_dir: $("#f-download-dir").value.trim(),
      notify: $("#f-notify").checked,
      sound: $("#f-sound").checked,
      notify_sound: $("#f-sound-tone").value || "1",
      hide_offline: $("#f-hide-offline").checked,
      start_with_windows: $("#f-autostart").checked
    };
    api("/api/settings", { method: "POST", body: { patch: patch } })
      .then(function (data) {
        applySettings(data.settings);
        toast(t("saved"));
        $("#settings-modal").hidden = true;
      })
      .catch(function (err) {
        toast(t("stateFailed"), String(err.message || err), "err");
      });
  }

  function showPeerInfo() {
    var conv = state.active;
    if (!conv || conv === BROADCAST) return;
    var peer = peerById(conv);
    var body = $("#peer-body");
    body.innerHTML = "";
    var head = el("div", "peer-head");
    head.appendChild(avatarNode(conv, peer ? peer.name : "?", "avatar--lg"));
    var info = el("div");
    info.appendChild(el("h3", "", peer ? peer.name : "?"));
    info.appendChild(el("span", "muted", statusText(peer)));
    head.appendChild(info);
    body.appendChild(head);
    var rows = el("div", "peer-rows");
    var data = [
      [t("hostLabel"), peer && peer.host ? peer.host : "—"],
      [t("ipLabel"), peer && peer.ip ? peer.ip : "—"],
      [t("portLabel"), nf(peer && peer.port ? peer.port : 0)],
      [t("statusLabel"), statusText(peer)],
      [t("lastSeenLabel"), peer && peer.lastSeen ? fmtDay(peer.lastSeen) + " " + fmtTime(peer.lastSeen) : "—"]
    ];
    if (peer && peer.message) data.unshift([t("statusMessage"), peer.message]);
    data.forEach(function (row) {
      var line = el("div", "peer-row");
      line.appendChild(el("span", "", row[0]));
      line.appendChild(el("span", "", row[1]));
      rows.appendChild(line);
    });
    body.appendChild(rows);
    $("#peer-modal").hidden = false;
  }

  /* ------------------------------------------------------------------ wiring */

  /* Chromium exposes a dropped folder only through the entries API; the plain
     file list has no children. Walk it before uploading so the whole tree goes. */
  function walkEntry(entry, prefix, out, done) {
    if (!entry) { done(); return; }
    if (entry.isFile) {
      entry.file(function (file) {
        out.push({ file: file, rel: prefix ? prefix + file.name : "" });
        done();
      }, function () { done(); });
      return;
    }
    if (!entry.isDirectory) { done(); return; }
    var reader = entry.createReader();
    var children = [];
    var next = function () {
      reader.readEntries(function (batch) {
        if (!batch.length) {
          if (!children.length) { done(); return; }
          var pending = children.length;
          var childPrefix = prefix + entry.name + "/";
          children.forEach(function (child) {
            walkEntry(child, childPrefix, out, function () {
              pending -= 1;
              if (!pending) done();
            });
          });
          return;
        }
        children = children.concat(Array.prototype.slice.call(batch));
        next();
      }, function () { done(); });
    };
    next();
  }

  function collectEntries(roots, done) {
    var out = [];
    var pending = roots.length;
    if (!pending) { done(out); return; }
    roots.forEach(function (entry) {
      walkEntry(entry, "", out, function () {
        pending -= 1;
        if (!pending) {
          out.sort(function (a, b) {
            return String(a.rel || a.file.name).localeCompare(String(b.rel || b.file.name));
          });
          done(out);
        }
      });
    });
  }

  function hasFileDrag(event) {
    var types = event.dataTransfer && event.dataTransfer.types;
    if (!types) return false;
    return Array.prototype.indexOf.call(types, "Files") >= 0;
  }

  function setDropHint(visible) {
    var overlay = $("#drop-overlay");
    if (overlay) overlay.hidden = !visible;
  }

  function wireDropZone() {
    var depth = 0;
    document.addEventListener("dragenter", function (event) {
      if (!hasFileDrag(event)) return;
      event.preventDefault();
      depth += 1;
      if (state.active) setDropHint(true);
    });
    document.addEventListener("dragover", function (event) {
      if (!hasFileDrag(event)) return;
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = state.active ? "copy" : "none";
    });
    document.addEventListener("dragleave", function (event) {
      if (!hasFileDrag(event)) return;
      depth = Math.max(0, depth - 1);
      if (depth === 0) setDropHint(false);
    });
    document.addEventListener("drop", function (event) {
      if (!hasFileDrag(event)) return;
      event.preventDefault();
      depth = 0;
      setDropHint(false);
      if (!state.active) {
        toast(t("attach"), t("selectChatFirst"), "err");
        return;
      }
      if (!$("#settings-modal").hidden || !$("#peer-modal").hidden || !$("#folder-modal").hidden) return;
      var transfer = event.dataTransfer;
      if (!transfer) return;
      var roots = [];
      var items = transfer.items;
      if (items && items.length && items[0].webkitGetAsEntry) {
        for (var i = 0; i < items.length; i += 1) {
          var entry = items[i].webkitGetAsEntry();
          if (entry) roots.push(entry);
        }
      }
      if (roots.length) {
        collectEntries(roots, function (collected) {
          if (!collected.length) {
            toast(t("attach"), t("folderEmpty"), "err");
            return;
          }
          uploadBatch(collected);
        });
        return;
      }
      var files = Array.prototype.slice.call(transfer.files || []).map(function (file) {
        return { file: file, rel: "" };
      });
      uploadBatch(files);
    });
  }

  function wire() {
    wireDropZone();
    $("#btn-settings").addEventListener("click", openSettings);
    $("#btn-pick-download").addEventListener("click", pickDownloadFolder);
    $("#btn-open-download").addEventListener("click", openDownloadFolder);
    $("#btn-close-folder").addEventListener("click", closeFolderPicker);
    $("#btn-folder-cancel").addEventListener("click", closeFolderPicker);
    $("#btn-folder-choose").addEventListener("click", chooseFolder);
    $("#btn-folder-up").addEventListener("click", folderUp);
    $("#btn-folder-new").addEventListener("click", createFolder);
    $("#btn-folder-go").addEventListener("click", function () {
      loadFolder($("#folder-path").value.trim());
    });
    $("#folder-path").addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        loadFolder($("#folder-path").value.trim());
      }
    });
    $("#folder-new-name").addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        createFolder();
      }
    });
    $("#folder-modal").addEventListener("click", function (event) {
      if (event.target === $("#folder-modal")) closeFolderPicker();
    });
    $("#btn-close-settings").addEventListener("click", function () { $("#settings-modal").hidden = true; });
    $("#btn-save-settings").addEventListener("click", saveSettings);
    $("#f-sound-tone").addEventListener("change", previewSound);
    $("#settings-modal").addEventListener("click", function (event) {
      if (event.target === $("#settings-modal")) $("#settings-modal").hidden = true;
    });
    $$("#settings-tabs .tab").forEach(function (tab) {
      tab.addEventListener("click", function () {
        $$("#settings-tabs .tab").forEach(function (node) { node.classList.remove("active"); });
        tab.classList.add("active");
        $$(".panes .pane").forEach(function (pane) {
          pane.classList.toggle("active", pane.dataset.pane === tab.dataset.tab);
        });
        renderNetStats();
      });
    });
    $("#btn-clear").addEventListener("click", function () {
      if (!state.active) return;
      if (!window.confirm(t("confirmClear"))) return;
      api("/api/clear", { method: "POST", body: { conv: state.active } }).then(function () {
        state.messages[state.active] = [];
        delete state.last[state.active];
        state.unread[state.active] = 0;
        renderMessages();
        renderList();
        toast(t("cleared"));
      });
    });

    $("#composer").addEventListener("submit", function (event) {
      event.preventDefault();
      sendMessage();
    });
    var typingSent = 0;
    $("#input").addEventListener("input", function () {
      autoGrow();
      var now = Date.now();
      if (state.active && state.active !== BROADCAST && now - typingSent > 2500) {
        typingSent = now;
        api("/api/typing", { method: "POST", body: { peerId: state.active } }).catch(function () {});
      }
    });
    $("#input").addEventListener("keydown", function (event) {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        sendMessage();
      }
    });
    $("#btn-attach").addEventListener("click", function () { $("#file-input").click(); });
    $("#file-input").addEventListener("change", function (event) {
      var files = Array.prototype.slice.call(event.target.files || []);
      files.forEach(uploadFile);
      event.target.value = "";
    });
    $("#btn-back").addEventListener("click", function () {
      document.querySelector(".app").classList.remove("chat-open");
      state.active = null;
      $("#chat-shell").hidden = true;
      $("#empty-state").hidden = false;
      renderList();
    });
    $("#btn-peer-info").addEventListener("click", showPeerInfo);
    $("#btn-close-peer").addEventListener("click", function () { $("#peer-modal").hidden = true; });
    $("#peer-modal").addEventListener("click", function (event) {
      if (event.target === $("#peer-modal")) $("#peer-modal").hidden = true;
    });

    $("#btn-status").addEventListener("click", function () {
      var order = ["online", "away", "busy", "invisible"];
      var current = state.settings.status || "online";
      var next = order[(order.indexOf(current) + 1) % order.length];
      setStatus(next);
    });

    $("#search").addEventListener("input", function (event) {
      state.query = event.target.value.trim();
      if (state.query.length >= 2) {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(function () {
          api("/api/search?q=" + encodeURIComponent(state.query)).then(function (data) {
            state.results = (data.messages || []).length ? data.messages : [];
            renderList();
          });
        }, 240);
      } else {
        state.results = null;
        renderList();
      }
    });

    $("#messages").addEventListener("click", function (event) {
      var button = event.target.closest("[data-action]");
      if (!button) return;
      var action = button.dataset.action;
      var tid = button.dataset.tid;
      var id = button.dataset.id;
      if (action === "accept" && tid) {
        api("/api/transfer/accept", { method: "POST", body: { tid: tid } }).catch(function () {});
      } else if (action === "decline" && tid) {
        api("/api/transfer/decline", { method: "POST", body: { tid: tid } }).catch(function () {});
      } else if (action === "folder-accept" && id) {
        api("/api/folder/accept", { method: "POST", body: { id: id } }).catch(function (err) {
          toast(t("stateFailed"), String(err.message || err), "err");
        });
      } else if (action === "folder-decline" && id) {
        api("/api/folder/decline", { method: "POST", body: { id: id } }).catch(function (err) {
          toast(t("stateFailed"), String(err.message || err), "err");
        });
      } else if (action === "edit" && id) {
        startEdit(id);
      } else if ((action === "open" || action === "reveal") && id) {
        var msg = state.index[id];
        var path = msg && msg.meta ? msg.meta.path : "";
        if (!path) return;
        api("/api/open", { method: "POST", body: { path: path, reveal: action === "reveal" } }).catch(function (err) {
          toast(t("stateFailed"), String(err.message || err), "err");
        });
      }
    });

    var searchTimer = null;

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        $("#settings-modal").hidden = true;
        $("#peer-modal").hidden = true;
        $("#folder-modal").hidden = true;
        var pop = $(".emoji-pop");
        if (pop) pop.remove();
        return;
      }
      var tag = (document.activeElement && document.activeElement.tagName) || "";
      if (event.key === "/" && tag !== "INPUT" && tag !== "TEXTAREA") {
        event.preventDefault();
        $("#search").focus();
      }
    });

    var emojiGroups = [
      {
        tab: "😀", label: "emojiFaces",
        items: ["😀", "😃", "😄", "😁", "😆", "😅", "😂", "🤣", "😊", "😇", "🙂", "🙃", "😉", "😌", "😍", "🥰", "😘", "😗", "😙", "😚", "😋", "😛", "😜", "🤪", "😝", "🤑", "🤗", "🤔", "🤭", "🤫", "🤨", "😐", "😑", "😶", "😏", "😒", "🙄", "😬", "😮", "😯", "😲", "😳", "🥺", "😢", "😭", "😤", "😠", "😡", "🤯", "😴", "🤤", "😪", "😵", "🤐", "🥴", "🤢", "🤮", "🤧", "😷", "🤒", "🤕", "🥳", "😎", "🤓", "🧐"]
      },
      {
        tab: "🙌", label: "emojiGestures",
        items: ["👍", "👎", "👌", "✌️", "🤞", "🤟", "🤘", "🤙", "👈", "👉", "👆", "👇", "☝️", "✋", "🤚", "🖐️", "🖖", "👋", "🤝", "🙏", "💪", "🦾", "🫶", "👏", "🙌", "👐", "🤲", "🤜", "🤛", "✊", "👊", "🫰", "🫱", "🫲", "🫳", "🫴"]
      },
      {
        tab: "❤️", label: "emojiHearts",
        items: ["❤️", "🧡", "💛", "💚", "💙", "💜", "🖤", "🤍", "🤎", "💔", "❣️", "💕", "💞", "💓", "💗", "💖", "💘", "💝", "💟", "♥️", "💌", "💋", "🫂", "💑", "💏", "🥰", "😍", "😘", "😻", "🫀"]
      },
      {
        tab: "💼", label: "emojiWork",
        items: ["💼", "🧑‍💻", "👩‍💻", "👨‍💻", "🖥️", "💻", "⌨️", "🖱️", "🖨️", "📱", "☎️", "📞", "📠", "📧", "📨", "📩", "📤", "📥", "📦", "📁", "📂", "🗂️", "📅", "📆", "🗓️", "📌", "📍", "📎", "🖇️", "📏", "📐", "✂️", "🗑️", "🔒", "🔓", "🔑", "🗝️", "💡", "🔦", "🧰", "🛠️", "⚙️", "🔧", "🔨", "🪛", "🧲", "🪜", "🏢", "🏭"]
      },
      {
        tab: "🍕", label: "emojiFood",
        items: ["🍕", "🍔", "🍟", "🌭", "🥪", "🌮", "🌯", "🥗", "🍿", "🧂", "🍎", "🍏", "🍐", "🍊", "🍋", "🍌", "🍉", "🍇", "🍓", "🫐", "🍒", "🍑", "🥭", "🍍", "🥥", "🥝", "🍅", "🥑", "🥦", "🌽", "🥕", "🍞", "🥐", "🥖", "🧀", "🥚", "🍳", "🥞", "🧇", "🍩", "🍪", "🎂", "🍰", "🧁", "🍫", "🍬", "🍭", "🍯", "☕", "🍵", "🧋", "🥤", "🍺"]
      },
      {
        tab: "⚽", label: "emojiActivity",
        items: ["⚽", "🏀", "🏈", "⚾", "🎾", "🏐", "🏉", "🥏", "🎱", "🏓", "🏸", "🥅", "🏒", "🏑", "🏏", "🪃", "🥊", "🥋", "🎽", "🛹", "🛼", "🛷", "⛸️", "🏂", "🏋️", "🤸", "⛹️", "🤺", "🤾", "🏌️", "🏇", "🧘", "🏄", "🏊", "🚴", "🚵", "🧗", "🏆", "🥇", "🥈", "🥉", "🎯", "🎮", "🕹️", "🎲", "🎰", "🎳", "🎸", "🎹", "🎺", "🎻", "🥁", "🎤"]
      },
      {
        tab: "🚀", label: "emojiObjects",
        items: ["🚀", "✈️", "🚗", "🚕", "🚌", "🚎", "🚓", "🚑", "🚒", "🚚", "🚛", "🚜", "🛴", "🚲", "🛵", "🏍️", "🚨", "🚔", "🚦", "🗺️", "🧭", "⛽", "🚧", "🏗️", "🏠", "🏡", "🏢", "🏥", "🏦", "🏨", "🏫", "🏬", "🏭", "🏰", "⛪", "🕌", "🛕", "🗼", "🗽", "🌉", "🌁", "🌃", "🌄", "🌅", "🌇", "🌆", "🌌", "🌍", "🌎", "🌏", "🌙", "🌛", "⭐", "🌟", "✨", "⚡", "🔥", "🌈", "☀️", "🌤️", "⛅", "🌧️", "⛈️", "❄️", "☃️", "🌊"]
      },
      {
        tab: "✅", label: "emojiSymbols",
        items: ["✅", "❌", "❗", "❓", "⚠️", "♻️", "🔰", "🆗", "🆕", "🆓", "🆒", "🆙", "🆘", "⛔", "🚫", "💯", "🔢", "🔠", "🔡", "🔤", "▶️", "⏸️", "⏹️", "⏺️", "⏭️", "⏮️", "⏩", "⏪", "🔀", "🔁", "🔂", "🔄", "🔃", "➕", "➖", "➗", "✖️", "♾️", "💲", "💱", "💰", "💳", "🧾", "📈", "📉", "📊", "📋", "📝", "✏️", "🖊️", "🖋️", "🔍", "🔎", "🔔", "🔕", "🎵", "🎶", "💤", "💬", "💭", "🗯️", "🕐", "🕑", "🕒", "🕓", "🕔", "🕕", "⏰", "⏳", "⌛"]
      }
    ];

    $("#btn-emoji").addEventListener("click", function (event) {
      event.stopPropagation();
      var existing = $(".emoji-pop");
      if (existing) { existing.remove(); return; }
      var pop = el("div", "emoji-pop");
      pop.setAttribute("role", "dialog");
      pop.setAttribute("aria-label", t("emoji"));
      var tabs = el("div", "emoji-tabs");
      var grid = el("div", "emoji-grid");
      var active = 0;
      var paint = function (index) {
        active = index;
        Array.prototype.forEach.call(tabs.children, function (node, i) {
          node.classList.toggle("active", i === active);
        });
        grid.innerHTML = "";
        emojiGroups[index].items.forEach(function (emoji) {
          var button = el("button", "", emoji);
          button.type = "button";
          button.addEventListener("click", function () {
            var input = $("#input");
            var start = typeof input.selectionStart === "number" ? input.selectionStart : input.value.length;
            var end = typeof input.selectionEnd === "number" ? input.selectionEnd : start;
            input.value = input.value.slice(0, start) + emoji + input.value.slice(end);
            var caret = start + emoji.length;
            input.focus();
            input.setSelectionRange(caret, caret);
            autoGrow();
          });
          grid.appendChild(button);
        });
        grid.scrollTop = 0;
      };
      emojiGroups.forEach(function (group, index) {
        var tab = el("button", "emoji-tab", group.tab);
        tab.type = "button";
        tab.title = t(group.label);
        tab.setAttribute("aria-label", t(group.label));
        tab.addEventListener("click", function () { paint(index); });
        tabs.appendChild(tab);
      });
      pop.appendChild(tabs);
      pop.appendChild(grid);
      pop.addEventListener("click", function (clickEvent) { clickEvent.stopPropagation(); });
      $("#chat-shell").appendChild(pop);
      paint(0);
      document.addEventListener("click", function closer() {
        pop.remove();
        document.removeEventListener("click", closer);
      }, { once: true });
    });

    window.addEventListener("focus", function () {
      if (state.active) markRead(state.active);
    });
    window.addEventListener("resize", autoGrow);
  }

  function boot() {
    api("/api/state").then(function (data) {
      state.me = data.me;
      state.peers = data.peers || [];
      state.settings = data.settings || {};
      (data.conversations || []).forEach(function (conv) {
        state.last[conv.conv] = conv;
        if (conv.unread) state.unread[conv.conv] = conv.unread;
      });
      (data.transfers || []).forEach(function (transfer) {
        state.transfers[transfer.tid] = transfer;
      });
      applySettings(state.settings);
      updateNetInfo();
      updateTitle();
      wire();
      connect();
      setInterval(function () {
        api("/api/beat", { method: "POST", body: {} }).catch(function () {});
      }, 3000);
      if (data.network && data.network.error) {
        toast("SoftRose", data.network.error, "err");
      }
    }).catch(function (err) {
      toast("SoftRose", String(err.message || err), "err");
    });
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
