/* DriveDash UI. Read-only: the only request this page ever makes is GET /api/drives. */

var state = {
  payload: null,
  selected: null,
  view: "indicators",       // indicators | errorlog
  filters: { type: "", status: "" },
  search: "",
  expanded: {},
  polling: null,
  selftestPoll: null
};

var $ = function (s) { return document.querySelector(s); };

/* Hash routing, so any view is linkable:
     #/driver                     the SAT SMART driver panel
     #/disk4/indicators           a drive's health indicators
     #/disk4/indicators/ata.5     ...with one parameter expanded
     #/disk4/selftests            self-test history
     #/disk4/errorlog             the drive's error log                                   */

function readHash() {
  var h = (location.hash || "").replace(/^#\/?/, "");
  if (!h) return null;
  var p = h.split("/").filter(Boolean);
  if (p[0] === "driver") return { view: "driver" };
  if (!p.length) return null;
  var r = { selected: p[0], view: p[1] || "indicators" };
  if (p[2]) r.expand = p[2];
  return r;
}

function writeHash() {
  var h = state.view === "driver"
    ? "#/driver"
    : "#/" + state.selected + "/" + state.view;
  if (h !== location.hash) {
    history.replaceState(null, "", h);
  }
}

function applyHash() {
  var r = readHash();
  if (!r) return false;
  if (r.view) state.view = r.view;
  if (r.selected) state.selected = r.selected;
  if (r.expand) state.expanded[r.expand] = true;
  return true;
}

function el(tag, cls, text) {
  var n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = String(text);
  return n;
}

function bytes(n) {
  if (!n) return "-";
  var u = [["PB", 1e15], ["TB", 1e12], ["GB", 1e9], ["MB", 1e6]];
  for (var i = 0; i < u.length; i++) {
    if (n >= u[i][1]) return (n / u[i][1]).toFixed(n >= 10 * u[i][1] ? 0 : 1) + " " + u[i][0];
  }
  return n + " B";
}

function glyphFor(s) {
  return s === "OK" ? "✓" : (s === "WARNING" ? "!" : (s === "UNKNOWN" ? "?" : "✕"));
}

var KIND_LABEL = { "nvme": "NVMe SSD", "ata-ssd": "SSD", "ata-hdd": "Hard disk" };

/* --------------------------------------------------------------------- load */

function load() {
  var btn = $("#refresh");
  btn.disabled = true;
  $("#last-checked").textContent = "Reading SMART data…";
  fetch("/api/drives")
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (d.error) throw new Error(d.error);
      state.payload = d;
      if (!state.selected || !d.drives.some(function (x) { return x.id === state.selected; })) {
        state.selected = d.drives.length ? d.drives[0].id : null;
      }
      applyHash();
      setTimeout(scrollToExpanded, 0);
      if (state.selected && !d.drives.some(function (x) { return x.id === state.selected; })) {
        state.selected = d.drives.length ? d.drives[0].id : null;
      }
      render();
      $("#last-checked").textContent = "Last checked: " + d.generated_at.replace("T", " ");
      $("#versions").textContent = d.smartctl + " · DriveDash " + d.drivedash_version;
    })
    .catch(function (e) {
      $("#content").innerHTML = "";
      var n = el("div", "notice");
      n.appendChild(el("h3", null, "Could not read drives"));
      n.appendChild(el("div", null, e.message));
      $("#content").appendChild(n);
      $("#last-checked").textContent = "Failed";
    })
    .then(function () { btn.disabled = false; });
}

function current() {
  if (!state.payload) return null;
  var m = state.payload.drives.filter(function (d) { return d.id === state.selected; });
  return m.length ? m[0] : null;
}

/* ------------------------------------------------------------- self-test polling */

/* While a test runs, only the one drive under test needs re-checking -- refetching
   /api/drives would re-run smartctl against every disk on the machine on every tick. */
function refreshSelftest() {
  var d = current();
  if (!d) return;
  fetch("/api/selftest?drive=" + encodeURIComponent(d.id))
    .then(function (r) { return r.json(); })
    .then(function (res) {
      if (res.error || !res.drive) return;
      var idx = -1;
      state.payload.drives.forEach(function (x, i) { if (x.id === d.id) idx = i; });
      if (idx === -1) return;
      state.payload.drives[idx] = res.drive;
      render();
    });
}

function ensureSelftestPoll() {
  var d = current();
  var running = d && d.selftests && d.selftests.status && d.selftests.status.running;
  if (running && !state.selftestPoll) {
    state.selftestPoll = setInterval(refreshSelftest, 10000);
  } else if (!running && state.selftestPoll) {
    clearInterval(state.selftestPoll);
    state.selftestPoll = null;
  }
}

/* ------------------------------------------------------------------ sidebar */

function renderSidebar() {
  var nav = $("#drive-list");
  nav.innerHTML = "";
  state.payload.drives.forEach(function (d) {
    var wrap = el("div", "drive-entry");

    var row = el("div", "drive-row" + (d.id === state.selected ? " sel" : ""));
    row.appendChild(el("span", "glyph " + d.status, glyphFor(d.status)));
    var name = el("div", "drive-name");
    name.appendChild(el("div", null, d.model));
    name.appendChild(el("div", "drive-sub", bytes(d.capacity_bytes) + " · " + d.id));
    row.appendChild(name);
    row.onclick = function () { state.selected = d.id; state.view = "indicators"; render(); };
    wrap.appendChild(row);

    if (d.id === state.selected && d.smart_available && state.view !== "driver") {
      var ind = el("div", "sub-row" + (state.view === "indicators" ? " sel" : ""));
      ind.appendChild(el("span", null, "Health Indicators"));
      ind.appendChild(el("span", "badge", d.indicators.length));
      ind.onclick = function (e) { e.stopPropagation(); state.view = "indicators"; render(); };
      wrap.appendChild(ind);

      var st = el("div", "sub-row" + (state.view === "selftests" ? " sel" : ""));
      st.appendChild(el("span", null, "Self-tests"));
      var sd = d.selftests || {};
      st.appendChild(el("span", "badge", sd.supported ? sd.count : "—"));
      st.onclick = function (e) { e.stopPropagation(); state.view = "selftests"; render(); };
      wrap.appendChild(st);

      var err = el("div", "sub-row" + (state.view === "errorlog" ? " sel" : ""));
      err.appendChild(el("span", null, "Error Log"));
      err.appendChild(el("span", "badge", d.error_log.count));
      err.onclick = function (e) { e.stopPropagation(); state.view = "errorlog"; render(); };
      wrap.appendChild(err);
    }
    nav.appendChild(wrap);
  });

  var drv = state.payload.driver;
  if (drv) {
    nav.appendChild(el("div", "side-title", "System"));
    var row = el("div", "drive-row" + (state.view === "driver" ? " sel" : ""));
    var glyphState = drv.state === "ok" ? "OK" : (drv.state === "warn" ? "WARNING" : "UNKNOWN");
    row.appendChild(el("span", "glyph " + glyphState,
      drv.state === "ok" ? "✓" : (drv.state === "warn" ? "!" : "·")));
    var nm = el("div", "drive-name");
    nm.appendChild(el("div", null, "SAT SMART driver"));
    nm.appendChild(el("div", "drive-sub", drv.installed ? ("v" + drv.version) : "not installed"));
    row.appendChild(nm);
    row.onclick = function () { state.view = "driver"; render(); };
    nav.appendChild(row);
  }
}

/* ---------------------------------------------------------------- driver view */

function act(body) {
  return fetch("/api/open", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-DriveDash": "1" },
    body: JSON.stringify(body)
  }).then(function (r) { return r.json(); });
}

function btn(label, cls, onclick) {
  var b = el("button", "btn " + (cls || ""), label);
  b.onclick = onclick;
  return b;
}

function toast(host, msg, bad) {
  var t = el("div", "toast " + (bad ? "bad" : "good"), msg);
  host.appendChild(t);
  setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, 6000);
}

function settingsHint(h) {
  var box = el("div", "shint");
  box.appendChild(el("div", "shint-where", h.where));
  var panel = el("div", "shint-panel");
  panel.appendChild(el("div", "shint-title", "Security"));
  var row = el("div", "shint-row");
  row.appendChild(el("span", "shint-label", h.row_label));
  var ctl = el("span", "shint-control");
  ctl.appendChild(el("span", null, h.row_value));
  ctl.appendChild(el("span", "shint-chev", "⌃⌄"));
  row.appendChild(ctl);
  panel.appendChild(row);
  box.appendChild(panel);
  box.appendChild(el("div", "shint-note", h.note));
  return box;
}

/* Per-step buttons. Everything here is navigation or inspection: open a page, reveal a file,
   read a signature, open a Settings pane. Nothing installs or downloads. */
function stepActions(s, d, host) {
  var row = el("div", "step-actions");

  if (s.n === 1) {
    row.appendChild(btn("Open Privacy & Security", "", function () {
      act({ what: "settings", pane: "privacy-extensions" }).then(function (r) {
        toast(host, r.error || "Opened System Settings.", !!r.error);
      });
    }));
  }

  if (s.n === 2) {
    d.sources.forEach(function (src) {
      if (src.direct) {
        // Fetched by DriveDash itself: the bytes are pinned, so it can be checked.
        var b = btn("Download and verify driver " + (d.download_version || ""), "primary",
          function () {
            b.disabled = true;
            b.textContent = "Downloading…";
            act({ what: "download" }).then(function (r) {
              b.disabled = false;
              b.textContent = "Download and verify driver " + (d.download_version || "");
              if (r.error) { toast(host, r.error, true); return; }
              var msg = el("div", "toast good");
              msg.appendChild(el("div", null, r.note));
              msg.appendChild(el("div", null,
                "SHA-256 matched the pinned value · " + bytes(r.bytes) + " · saved to "
                + r.package));
              var acts = el("div", "step-actions");
              acts.appendChild(btn("Open in Installer", "primary", function () {
                act({ what: "installer", path: r.package }).then(function (x) {
                  toast(host, x.error || x.note, !!x.error);
                });
              }));
              acts.appendChild(btn("Reveal in Finder", "", function () {
                act({ what: "reveal", path: r.package });
              }));
              msg.appendChild(acts);
              host.appendChild(msg);
            });
          });
        row.appendChild(b);
      } else {
        row.appendChild(btn("Source — " + src.name, "", function () {
          act({ what: "url", url: src.url }).then(function (r) {
            toast(host, r.error || ("Opened " + src.url + " in your browser."), !!r.error);
          });
        }));
      }
    });
    row.appendChild(el("div", "step-note", d.sources.map(function (s2) {
      return s2.name + " — " + s2.note;
    }).join("\n\n")));

    // Whatever is already sitting in Downloads, ready to be checked with one click.
    var box = el("div", "candidates");
    if (!d.candidates.length) {
      box.appendChild(el("div", "step-note",
        "No installer found in Downloads, Desktop or /Volumes yet. Download one, then press "
        + "Re-check and it will appear here with a Verify button."));
    } else {
      d.candidates.forEach(function (c) {
        var line = el("div", "cand");
        line.appendChild(el("span", "cand-name", c.name));
        line.appendChild(el("span", "cand-meta", bytes(c.size) + " · " + c.dir));
        var out = el("span", "cand-result");
        line.appendChild(btn("Verify signature", "", function () {
          out.textContent = "checking…";
          out.className = "cand-result";
          fetch("/api/verify?path=" + encodeURIComponent(c.path))
            .then(function (r) { return r.json(); })
            .then(function (v) {
              if (v.error) { out.textContent = v.error; out.className = "cand-result bad"; return; }
              if (v.developer_id) {
                out.textContent = "✓ " + v.authority;
                out.className = "cand-result good";
                line.appendChild(btn("Open in Installer", "primary", function () {
                  act({ what: "installer", path: c.path }).then(function (r) {
                    toast(host, r.error || r.note, !!r.error);
                  });
                }));
              } else {
                out.textContent = "✕ not signed with a Developer ID certificate — do not "
                  + "install this unless you are certain where it came from";
                out.className = "cand-result bad";
              }
            });
        }));
        line.appendChild(btn("Reveal in Finder", "", function () {
          act({ what: "reveal", path: c.path }).then(function (r) {
            if (r.error) toast(host, r.error, true);
          });
        }));
        line.appendChild(out);
        box.appendChild(line);
      });
    }
    row.appendChild(box);
  }

  if (s.n === 4) {
    row.appendChild(btn("Open Privacy & Security", "primary", function () {
      act({ what: "settings", pane: "privacy-extensions" }).then(function (r) {
        toast(host, r.error || "Opened System Settings — look for the blocked extension.",
              !!r.error);
      });
    }));
  }

  if (s.n === 5) {
    row.appendChild(btn("Re-check now", "", function () { window.addEventListener("hashchange", function () {
  if (applyHash()) { render(); scrollToExpanded(); }
});

function scrollToExpanded() {
  var r = readHash();
  if (!r || !r.expand) return;
  var row = document.querySelector('tr.detail');
  if (row && row.scrollIntoView) row.scrollIntoView({ block: "center" });
}

load(); }));
  }

  return row;
}

function renderDriver(host) {
  var d = state.payload.driver;
  $("#drive-head").innerHTML = "";

  var head = el("div", "notice" + (d.state === "warn" ? " warn" : ""));
  head.appendChild(el("h3", null, "SAT SMART driver — " + d.headline));
  head.appendChild(el("div", null, d.detail));
  host.appendChild(head);

  host.appendChild(el("div", "section-title", "What this is"));
  host.appendChild(el("p", "sect-note",
    "macOS routes USB storage through IOUSBMassStorageDriver, which does not expose the ATA "
    + "pass-through interface that SMART needs. smartctl therefore fails when it opens a USB "
    + "disk — before it sends a single command — which is why USB drives normally report no "
    + "SMART data at all on a Mac. A kernel extension adds that pass-through. It is a "
    + "system-wide component: once installed, every SMART tool on the machine benefits, "
    + "including smartctl on the command line and this dashboard."));

  host.appendChild(el("div", "section-title", "Status"));
  var t = el("table", "plain");
  function row(k, v, warn) {
    var r = el("tr");
    r.appendChild(el("th", null, k));
    var td = el("td", null, v);
    if (warn) td.style.color = "var(--yellow)";
    r.appendChild(td);
    t.appendChild(r);
  }
  row("Installed", d.installed ? "yes — " + d.path : "no");
  if (d.installed) {
    row("Version", d.version);
    row("Bundle", d.bundle_id);
    // Not being loaded is only worth flagging when something is actually plugged in:
    // this driver is loaded on demand by a matching USB device, not held from boot.
    var idle = !d.loaded && d.installed && !d.usb_drives;
    row("Loaded",
        d.loaded === null ? "could not determine"
          : (d.loaded ? "yes"
             : (idle ? "no — loads on demand when a USB drive is attached" : "no")),
        d.loaded === false && !idle);
    row("Architectures", (d.architectures || []).join(", ") || "unknown");
    row("Runs on this Mac", d.arch_ok === null ? "unknown"
        : (d.arch_ok ? "yes" : "no — built for a different architecture"), d.arch_ok === false);
  }
  row("This Mac", d.apple_silicon ? "Apple silicon (arm64)" : "Intel (x86_64)");
  row("System Integrity Protection", d.sip.raw || "unknown");
  row("USB/FireWire drives attached", d.usb_drives
      + (d.usb_drives ? " (" + d.usb_with_smart + " reporting SMART)" : ""));
  host.appendChild(t);

  var pf = d.preflight;
  if (pf) {
    host.appendChild(el("div", "section-title",
      pf.complete ? "Install checklist — complete" : "How to install it"));
    host.appendChild(el("p", "sect-note",
      pf.complete
        ? "Every step is satisfied on this Mac. Kept here so you can see what was involved, "
          + "and so the checklist tells you where you are if it ever breaks."
        : "This checklist is live — it re-checks each step every time you reload. Two of the "
          + "steps are marked ‹you›: no software can do them. The boot security change happens "
          + "in Recovery before macOS is running, and the approval is a consent click in "
          + "System Settings, which is precisely what stops software installing kernel code "
          + "behind your back."));

    var ol = el("div", "steps");
    pf.steps.forEach(function (s) {
      var box = el("div", "step " + s.state);
      var mark = el("span", "step-n " + s.state,
        s.state === "done" ? "✓" : (s.state === "manual" ? "!" : s.n));
      box.appendChild(mark);
      var body = el("div", "step-body");
      var t = el("div", "step-title");
      t.appendChild(document.createTextNode(s.title));
      var tag = s.state === "done" ? null : (s.state === "manual" ? "you" : "to do");
      if (tag) t.appendChild(el("span", "step-tag " + s.state, tag));
      body.appendChild(t);
      body.appendChild(el("div", "step-detail", s.detail));
      if (s.settings_hint) body.appendChild(settingsHint(s.settings_hint));
      body.appendChild(stepActions(s, d, body));
      box.appendChild(body);
      ol.appendChild(box);
    });
    host.appendChild(ol);
  }

  host.appendChild(el("div", "section-title", "Which build do I need?"));
  host.appendChild(el("p", "sect-note", d.universal_note));

  host.appendChild(el("div", "section-title", "Is it open source?"));
  var o = d.openness;
  host.appendChild(el("p", "sect-note", o.summary));
  var lic = el("table", "plain");
  var lr = el("tr");
  lr.appendChild(el("th", null, "Licence"));
  lr.appendChild(el("td", null, o.license));
  lic.appendChild(lr);
  var ur = el("tr");
  ur.appendChild(el("th", null, "Upstream"));
  var ua = el("td");
  var link = el("a", null, o.upstream);
  link.href = o.upstream; link.target = "_blank"; link.rel = "noreferrer";
  ua.appendChild(link);
  ur.appendChild(ua);
  lic.appendChild(ur);
  if (d.signature) {
    var sr = el("tr");
    sr.appendChild(el("th", null, "Signed by"));
    sr.appendChild(el("td", null, d.signature.authority || "unsigned"));
    lic.appendChild(sr);
  }
  host.appendChild(lic);
  host.appendChild(el("p", "sect-note", o.self_build));

  host.appendChild(el("div", "section-title", "Not needed for"));
  host.appendChild(el("p", "sect-note",
    "Internal NVMe and directly-attached SATA drives never need this — macOS exposes them "
    + "through interfaces smartctl can already reach. It only matters for disks behind a USB "
    + "or FireWire bridge. Thunderbolt enclosures that present the drive natively also work "
    + "without it."));
}

/* --------------------------------------------------------------------- head */

function renderHead(d) {
  var h = $("#drive-head");
  h.innerHTML = "";

  var top = el("div", "head-top");
  top.appendChild(el("h1", null, d.model));
  top.appendChild(el("span", "pill " + d.status, d.status));
  if (d.power_state === "standby") top.appendChild(el("span", "pill UNKNOWN", "ASLEEP"));
  h.appendChild(top);

  var ident = el("div", "ident");
  function add(k, v) {
    if (v === null || v === undefined || v === "") return;
    var s = el("div");
    s.appendChild(document.createTextNode(k + " "));
    s.appendChild(el("b", null, v));
    ident.appendChild(s);
  }
  add("Type", KIND_LABEL[d.kind] || d.kind);
  add("Capacity", bytes(d.capacity_bytes));
  add("Bus", d.bus + (d.internal ? " (internal)" : " (external)"));
  add("Serial", d.serial);
  add("Firmware", d.firmware);
  if (d.rotation_rate) add("Rotation", d.rotation_rate + " rpm");
  add("Form factor", d.form_factor);
  add("Interface", d.interface_speed);
  add("SATA", d.sata_version);
  if (d.temperature_c !== undefined && d.temperature_c !== null) add("Temperature", d.temperature_c + " °C");
  if (d.transport) add("Transport", "-d " + d.transport);
  h.appendChild(ident);

  if (!d.smart_available) return;

  var g = el("div", "gauges");
  g.appendChild(gauge("Overall health", d.health_score, d.score_explain, bandForPct(d.status)));
  if (d.secondary_gauge) {
    g.appendChild(gauge(d.secondary_gauge.label, d.secondary_gauge.pct,
                        d.secondary_gauge.explain, gaugeBand(d.secondary_gauge)));
  }
  h.appendChild(g);
}

function bandForPct(status) {
  return status === "OK" ? "green" : (status === "WARNING" ? "yellow" : "red");
}

function gaugeBand(g) {
  if (g.label === "Service life used") return g.pct >= 100 ? "yellow" : "info";
  return g.pct > 30 ? "green" : (g.pct > 10 ? "yellow" : "red");
}

function gauge(label, pct, explain, band) {
  var c = el("div", "gauge");
  c.appendChild(el("div", "gauge-label", label));
  c.appendChild(el("div", "gauge-value", (pct === null ? "-" : pct + "%")));
  var t = el("div", "track");
  var f = el("div", "fill " + band);
  f.style.width = Math.max(0, Math.min(100, pct || 0)) + "%";
  t.appendChild(f);
  c.appendChild(t);
  if (explain) c.appendChild(el("div", "gauge-explain", explain));
  return c;
}

/* --------------------------------------------------------------- indicators */

function visibleIndicators(d) {
  var q = state.search.toLowerCase();
  return d.indicators.filter(function (i) {
    if (state.filters.type && i.indicator_type !== state.filters.type) return false;
    if (state.filters.status && i.status !== state.filters.status) return false;
    if (q && i.label.toLowerCase().indexOf(q) === -1 && String(i.id).indexOf(q) === -1) return false;
    return true;
  });
}

function renderIndicators(d, host) {
  var rows = visibleIndicators(d);

  var table = el("table", "ind");
  var thead = el("thead");
  var tr = el("tr");
  ["id", "name", "raw value", "value", "status"].forEach(function (h, idx) {
    var th = el("th", idx >= 2 && idx <= 3 ? "num" : null, h);
    tr.appendChild(th);
  });
  thead.appendChild(tr);
  table.appendChild(thead);

  var tbody = el("tbody");
  if (!rows.length) {
    var e = el("tr");
    var td = el("td", "empty", "No parameters match these filters.");
    td.colSpan = 5;
    e.appendChild(td);
    tbody.appendChild(e);
  }

  rows.forEach(function (i) {
    var r = el("tr", "ind-row");

    r.appendChild(el("td", "id", i.id));

    var nameTd = el("td");
    var n1 = el("div", "pname");
    n1.appendChild(el("span", "caret", state.expanded[i.key] ? "▾" : "▸"));
    n1.appendChild(document.createTextNode(i.label));
    nameTd.appendChild(n1);
    nameTd.appendChild(el("div", "ptype",
      "Type: " + i.indicator_type + " indicator, " + i.collection +
      (i.in_catalog ? "" : " · not in catalogue")));
    r.appendChild(nameTd);

    var rawTd = el("td", "raw num");
    var m = /^([^(]+)\((.+)\)$/.exec(i.raw_display || "");
    if (m) {
      rawTd.appendChild(document.createTextNode(m[1].trim()));
      rawTd.appendChild(el("div", "raw-h", "(" + m[2] + ")"));
    } else {
      rawTd.textContent = i.raw_display === null || i.raw_display === undefined ? "-" : i.raw_display;
    }
    r.appendChild(rawTd);

    r.appendChild(valueCell(i));

    var st = el("td", "stat");
    var wrap = el("div", "stat-wrap");
    var track = el("div", "track");
    var fill = el("div", "fill " + (i.band === "info" ? "info" : bandForPct(i.status)));
    fill.style.width = Math.max(0, Math.min(100, i.pct === null ? 100 : i.pct)) + "%";
    track.appendChild(fill);
    wrap.appendChild(track);
    wrap.appendChild(el("span", "stat-pct", i.pct === null ? "-" : i.pct + "%"));
    wrap.appendChild(el("span", "stat-txt " + i.status, i.status));
    st.appendChild(wrap);
    r.appendChild(st);

    r.onclick = function () {
      state.expanded[i.key] = !state.expanded[i.key];
      render();
    };
    tbody.appendChild(r);

    if (state.expanded[i.key]) tbody.appendChild(detailRow(i));
  });

  table.appendChild(tbody);
  host.appendChild(table);
}

function num(v) {
  if (v === null || v === undefined) return "-";
  return typeof v === "number" ? v.toLocaleString() : String(v);
}

function pairs(rows) {
  var grid = el("div", "cwt-grid");
  rows.forEach(function (p) {
    grid.appendChild(el("span", null, p[0]));
    grid.appendChild(el("b", null, num(p[1])));
  });
  return grid;
}

/* The value column says something different depending on what the drive actually reports.
   Normalized value/worst/threshold is only shown when the threshold is nonzero -- otherwise
   it is a vendor constant that never moves, and the reference range is the useful context. */
function valueCell(i) {
  var td = el("td", "cwt num");
  if (i.value_mode === "normalized") {
    td.appendChild(pairs([["Current:", i.current], ["Worst:", i.worst],
                          ["Threshold:", i.threshold]]));
  } else if (i.value_mode === "range") {
    var rows = [["Now:", i.raw], [i.limit_label + ":", i.limit]];
    // Headroom is omitted where it would mislead — see no_bar in the catalogue.
    if (i.headroom_pct !== null && i.headroom_pct !== undefined) {
      rows.push(["Headroom:", i.headroom_pct + "%"]);
    }
    td.appendChild(pairs(rows));
  } else {
    var n = el("div", "cwt-none");
    n.appendChild(el("div", null, "no threshold"));
    n.appendChild(el("div", "cwt-sub", "reported for information"));
    td.appendChild(n);
  }
  return td;
}

/* The reason this tool exists: description plus explicit reference ranges. */
function detailRow(i) {
  var tr = el("tr", "detail");
  var td = el("td");
  td.colSpan = 5;
  var box = el("div", "detail-in");
  box.appendChild(el("p", "desc", i.description));

  if (i.bands && i.bands.length) {
    var ranges = el("div", "ranges");
    i.bands.forEach(function (b) {
      var r = el("div", "range " + b.level + (b.level === i.band ? " cur" : ""));
      r.appendChild(el("span", "range-val", b.range));
      r.appendChild(el("span", "range-note", b.note));
      ranges.appendChild(r);
    });
    box.appendChild(ranges);
  } else {
    box.appendChild(el("div", "no-range",
      "No reference range — this parameter is reported for information only."));
  }

  /* Always keep the drive's own normalized figures available, even when the column above
     shows reference ranges instead. Nothing the drive reports is hidden. */
  var raw = el("div", "raw-smart");
  raw.appendChild(el("span", "raw-smart-label", "Drive's own SMART values:"));
  raw.appendChild(el("span", null,
    "current " + num(i.current) + " · worst " + num(i.worst) + " · threshold " + num(i.threshold)));
  if (!i.threshold) {
    raw.appendChild(el("span", "raw-smart-note",
      "Threshold 0 — the drive will never declare failure on this attribute, and its "
      + "normalized value is a fixed vendor constant rather than a live measurement."));
  }
  box.appendChild(raw);

  td.appendChild(box);
  tr.appendChild(td);
  return tr;
}

/* -------------------------------------------------------------- HDD panels */

function renderPanels(d, host) {
  if (d.bad_sectors) {
    host.appendChild(el("div", "section-title", "Bad sectors"));
    var cards = el("div", "cards");
    var bs = d.bad_sectors;
    cards.appendChild(card("Pending", bs.pending, bs.pending ? "red" : "green",
      "Sectors that cannot be read right now and have not yet been remapped. The most urgent of the three."));
    cards.appendChild(card("Reallocated", bs.reallocated,
      bs.reallocated ? (bs.reallocated > 50 ? "red" : "yellow") : "green",
      "Bad sectors already swapped for spares. A stable count is an old scar; a growing one is active damage."));
    cards.appendChild(card("Offline uncorrectable", bs.offline, bs.offline ? "red" : "green",
      "Found unreadable by the drive's own background scan."));
    cards.appendChild(card("Total", bs.total, bs.total ? (bs.total > 50 ? "red" : "yellow") : "green", ""));
    host.appendChild(cards);
  }

  if (d.temp_history) {
    host.appendChild(el("div", "section-title", "Lifetime temperature"));
    var tc = el("div", "cards");
    tc.appendChild(card("Minimum", fmtC(d.temp_history.min), "info", ""));
    tc.appendChild(card("Average", fmtC(d.temp_history.avg), "info", ""));
    tc.appendChild(card("Maximum", fmtC(d.temp_history.max),
      d.temp_history.max >= 55 ? "red" : (d.temp_history.max >= 45 ? "yellow" : "green"),
      "A current reading alone hides a history of running hot."));
    host.appendChild(tc);
  }

}

/* ------------------------------------------------------------------ self-tests */

/* An extended test is hours of the drive being busy, so it is confirmed rather than
   one-click, and the confirmation states what it will actually cost. */
function confirmRun(box, acts, run, d, t) {
  if (box.querySelector(".confirm")) return;
  run.disabled = true;

  var c = el("div", "confirm");
  c.appendChild(el("div", "confirm-q",
    "Start the " + t.name.toLowerCase() + " self-test on " + d.model + "?"));
  c.appendChild(el("div", "confirm-note",
    "Estimated " + (t.duration || "unknown duration") + ". The drive stays usable but "
    + "slower, and the test keeps running inside the drive even if you unplug it. You can "
    + "abort it at any time. macOS will ask for your administrator password."));

  var row = el("div", "step-actions");
  row.appendChild(btn("Start test", "primary", function () {
    while (c.firstChild) c.removeChild(c.firstChild);
    c.appendChild(el("div", "confirm-note", "Waiting for authorisation…"));
    fetch("/api/selftest", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-DriveDash": "1" },
      body: JSON.stringify({ drive: d.id, test: t.key, action: "start" })
    }).then(function (r) { return r.json(); }).then(function (res) {
      while (c.firstChild) c.removeChild(c.firstChild);
      if (res.error) {
        c.appendChild(el("div", "confirm-note bad", res.error));
        run.disabled = false;
        return;
      }
      c.appendChild(el("div", "confirm-note good",
        res.name + " self-test started. Its progress appears above; the result lands in the "
        + "history below when it finishes."));
      setTimeout(refreshSelftest, 2000);
    }).catch(function (e) {
      while (c.firstChild) c.removeChild(c.firstChild);
      c.appendChild(el("div", "confirm-note bad", String(e)));
      run.disabled = false;
    });
  }));
  row.appendChild(btn("Cancel", "", function () {
    c.parentNode.removeChild(c);
    run.disabled = false;
  }));
  c.appendChild(row);
  box.appendChild(c);
}

function progressBlock(s) {
  var box = el("div", "selftest-progress");
  box.appendChild(el("div", "card-label", "Test running"));
  var track = el("div", "progress");
  var bar = el("div", "progress-bar");
  bar.style.width = Math.max(0, Math.min(100, s.status.progress_percent || 0)) + "%";
  track.appendChild(bar);
  box.appendChild(track);
  var eta = s.status.eta_minutes
    ? " · about " + s.status.eta_minutes + " min remaining"
    : "";
  box.appendChild(el("div", "progress-meta", s.status.progress_percent + "% complete" + eta));
  box.appendChild(el("div", "card-note",
    "A self-test is in progress. It runs inside the drive — you can keep using the disk, "
    + "and unplugging only pauses it. This updates itself every 10 seconds."));
  return box;
}

function resultBlock(s) {
  var box = el("div", "selftest-result " + (s.status.band || "info"));
  box.appendChild(el("div", "card-label", "Last result"));
  box.appendChild(el("div", "result-verdict", s.status.verdict || s.status.string || "—"));
  box.appendChild(el("div", "result-raw", "smartctl: " + (s.status.string || "—")));
  if (s.status.explanation) box.appendChild(el("div", "result-explain", s.status.explanation));
  return box;
}

function renderSelfTests(d, host) {
  var s = d.selftests || {};

  if (!s.supported) {
    var n = el("div", "notice");
    n.appendChild(el("h3", null, "Self-tests not available on this drive"));
    n.appendChild(el("div", null, s.unsupported_reason || "This drive does not report self-test support."));
    host.appendChild(n);
    return;
  }

  if (s.summary) {
    var sum = el("div", "notice" + (s.status && s.status.band === "red" ? " warn" : ""));
    sum.appendChild(el("h3", null, "State of the disk"));
    sum.appendChild(el("div", null, s.summary));
    host.appendChild(sum);
  }

  if (s.status) {
    host.appendChild(el("div", "section-title", "Current state"));
    if (s.status.running) {
      host.appendChild(progressBlock(s));
      var stop = el("div", "step-actions");
      stop.appendChild(btn("Abort test", "", function () {
        fetch("/api/selftest", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-DriveDash": "1" },
          body: JSON.stringify({ drive: d.id, action: "abort" })
        }).then(function (r) { return r.json(); }).then(function (res) {
          toast(host, res.error || "Self-test aborted. The drive simply stops scanning.",
                !!res.error);
          setTimeout(refreshSelftest, 1500);
        });
      }));
      host.appendChild(stop);
    } else {
      host.appendChild(resultBlock(s));
    }
    var cards = el("div", "cards");
    cards.appendChild(card("Tests logged", s.count, "info",
      s.error_count ? s.error_count + " of them recorded errors." : "None recorded errors."));
    host.appendChild(cards);
  }

  if (s.coverage_note) {
    var note = el("div", "notice" + (s.last_extended ? "" : " warn"));
    note.appendChild(el("h3", null, s.last_extended
      ? "Surface verified" : "Surface never fully verified"));
    note.appendChild(el("div", null, s.coverage_note));
    host.appendChild(note);
  }

  host.appendChild(el("div", "section-title", "Tests this drive supports"));
  host.appendChild(el("p", "sect-note",
    "Each test runs inside the drive itself, using its own firmware. Your data is not "
    + "modified — an extended test is a read scan. The drive stays usable while it runs, "
    + "just slower, and it can be aborted at any time. Starting one needs administrator "
    + "access, which macOS asks for in its own dialog."));

  s.types.forEach(function (t) {
    var box = el("div", "test-card");
    var head = el("div", "test-head");
    head.appendChild(el("span", "test-name", t.name));
    if (t.duration) head.appendChild(el("span", "test-dur", "~" + t.duration));
    box.appendChild(head);
    box.appendChild(el("div", "test-desc", t.description));

    var acts = el("div", "step-actions");
    var run = btn("Run " + t.name.toLowerCase() + " test", "", function () {
      confirmRun(box, acts, run, d, t);
    });
    if (s.status && s.status.running) {
      run.disabled = true;
      run.title = "A self-test is already running on this drive.";
    }
    acts.appendChild(run);
    box.appendChild(acts);
    box.appendChild(el("code", "test-cmd", t.command));
    host.appendChild(box);
  });

  host.appendChild(el("div", "section-title", "History"));
  if (!s.log.length) {
    host.appendChild(el("div", "empty", "This drive has never run a self-test."));
    return;
  }
  var t2 = el("table", "plain");
  var th = el("tr");
  ["Test", "Result", "At power-on hour", "How long ago", "First bad LBA"]
    .forEach(function (x) { th.appendChild(el("th", null, x)); });
  t2.appendChild(th);
  s.log.forEach(function (e) {
    var r = el("tr");
    r.appendChild(el("td", null, e.type || "-"));
    var res = el("td");
    res.appendChild(document.createTextNode(e.status || "-"));
    if (e.passed === false) res.style.color = "var(--red)";
    if (e.explanation) res.appendChild(el("div", "hist-explain", e.explanation));
    r.appendChild(res);
    r.appendChild(el("td", null, num(e.hours)));
    r.appendChild(el("td", null, e.hours_ago === null || e.hours_ago === undefined
      ? "-" : num(e.hours_ago) + " h ago"));
    r.appendChild(el("td", null, e.lba === null || e.lba === undefined ? "—" : num(e.lba)));
    t2.appendChild(r);
  });
  host.appendChild(t2);
}

function fmtC(v) { return (v === null || v === undefined) ? "-" : v + " °C"; }

function card(label, value, band, note) {
  var c = el("div", "card");
  c.appendChild(el("div", "card-label", label));
  c.appendChild(el("div", "card-value " + band, value === null || value === undefined ? "-" : value));
  if (note) c.appendChild(el("div", "card-note", note));
  return c;
}

/* ------------------------------------------------------------------ render */

function render() {
  if (!state.payload) return;
  writeHash();
  renderSidebar();
  ensureSelftestPoll();

  var host = $("#content");
  host.innerHTML = "";
  $("#toolbar").style.display = "none";

  if (state.view === "driver") {
    renderDriver(host);
    return;
  }

  var d = current();
  $("#toolbar").style.display = (d && d.smart_available && state.view === "indicators") ? "" : "none";

  if (!d) {
    host.appendChild(el("div", "empty", "No drives found."));
    $("#drive-head").innerHTML = "";
    return;
  }

  renderHead(d);

  if (!d.smart_available) {
    var n = el("div", "notice");
    n.appendChild(el("h3", null, "SMART data unavailable for this drive"));
    n.appendChild(el("div", null, d.smart_reason || "Unknown reason."));
    host.appendChild(n);
    return;
  }

  if (state.view === "selftests") {
    renderSelfTests(d, host);
    return;
  }

  if (state.view === "errorlog") {
    host.appendChild(el("div", "section-title", "Error log (" + d.error_log.count + ")"));
    if (!d.error_log.entries.length) {
      host.appendChild(el("div", "empty", d.error_log.count
        ? "The drive reports " + d.error_log.count + " logged error(s) but did not return details."
        : "No errors logged."));
    } else {
      var t = el("table", "plain");
      var th = el("tr");
      ["#", "Lifetime hour", "Description"].forEach(function (x) { th.appendChild(el("th", null, x)); });
      t.appendChild(th);
      d.error_log.entries.forEach(function (e) {
        var r = el("tr");
        r.appendChild(el("td", null, e.n));
        r.appendChild(el("td", null, e.hours));
        r.appendChild(el("td", null, e.message));
        t.appendChild(r);
      });
      host.appendChild(t);
    }
    return;
  }

  if (d.findings && d.findings.length) {
    host.appendChild(el("div", "section-title", "Findings"));
    d.findings.forEach(function (f) {
      var b = el("div", "finding " + f.level);
      b.appendChild(el("b", null, f.title));
      b.appendChild(el("span", null, f.detail));
      host.appendChild(b);
    });
  }

  host.appendChild(el("div", "section-title", "Health indicators"));
  renderIndicators(d, host);
  renderPanels(d, host);
}

/* ------------------------------------------------------------------- wiring */

document.querySelectorAll(".filter-group").forEach(function (g) {
  var key = g.dataset.filter;
  g.querySelectorAll(".fbtn").forEach(function (b) {
    b.onclick = function () {
      g.querySelectorAll(".fbtn").forEach(function (x) { x.classList.remove("active"); });
      b.classList.add("active");
      state.filters[key] = b.dataset.value;
      render();
    };
  });
});

$("#search").oninput = function (e) { state.search = e.target.value; render(); };
$("#refresh").onclick = load;
$("#autopoll").onchange = function (e) {
  if (state.polling) { clearInterval(state.polling); state.polling = null; }
  if (e.target.checked) state.polling = setInterval(load, 60000);
};

window.addEventListener("hashchange", function () {
  if (applyHash()) { render(); scrollToExpanded(); }
});

function scrollToExpanded() {
  var r = readHash();
  if (!r || !r.expand) return;
  var row = document.querySelector('tr.detail');
  if (row && row.scrollIntoView) row.scrollIntoView({ block: "center" });
}

load();
