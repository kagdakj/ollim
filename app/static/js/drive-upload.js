/**
 * 드라이브 업로더.
 *
 * 파일을 한 장씩 따로 요청해서 올린다(동시 3개). 예전에는 고른 파일 전부를 폼 하나에 담아
 * 한 번에 보냈는데, 그러면 MAX_CONTENT_LENGTH 가 "고른 파일 전체 합계"에 걸린다.
 * 폰 사진 10MB 짜리 몇십 장만 골라도 상한을 넘겨 413 이 났고, 그게 마치 "개수 제한"처럼
 * 보였다. 게다가 폼 제출은 진행 상황을 알려주지 않아서 큰 업로드는 그냥 멈춘 것처럼 보였다.
 *
 * 요청을 쪼개면 상한이 "파일 한 개"에만 걸려 장수 제한이 사실상 사라지고,
 * 한 장 끝날 때마다 진행률을 셀 수 있게 된다.
 */
(function () {
  "use strict";

  // 한 장씩 순차로 올리면 사진 200장은 너무 느리다. 3개면 서버에 부담을 주지 않으면서
  // 회선을 충분히 채운다. 진행률은 어차피 "완료된 장수" 기준이라 표시는 그대로 한 장씩 오른다.
  var CONCURRENCY = 3;

  var config = { url: "", path: "", stripMetadata: true, skipDuplicates: true };
  var panel = null;
  var el = {};
  var nextId = 1;

  var state = {
    queue: [],
    inFlight: {}, // id -> { name, percent }
    inFlightCount: 0,
    total: 0,
    completed: 0,
    stored: 0,
    duplicates: 0,
    failures: [], // { name, message, item }
    running: false,
  };

  // --- 패널 ---

  function ensurePanel() {
    if (panel) return;

    panel = document.createElement("div");
    panel.className =
      "fixed bottom-4 right-4 z-50 w-[min(20rem,calc(100vw-2rem))] overflow-hidden " +
      "rounded-2xl border border-neutral-200 bg-white shadow-xl";
    panel.innerHTML =
      '<div class="flex items-center justify-between border-b border-neutral-100 px-4 py-3">' +
      '  <span class="text-sm font-semibold text-neutral-900" data-role="title">업로드 중</span>' +
      '  <button type="button" class="text-xl leading-none text-neutral-400 hover:text-neutral-700" data-role="close" aria-label="닫기">&times;</button>' +
      "</div>" +
      '<div class="px-4 py-3">' +
      '  <div class="mb-1.5 flex items-baseline justify-between">' +
      '    <span class="text-sm font-medium text-neutral-900" data-role="count">0 / 0</span>' +
      '    <span class="text-xs text-neutral-400" data-role="percent">0%</span>' +
      "  </div>" +
      '  <div class="h-2 w-full overflow-hidden rounded-full bg-neutral-100">' +
      '    <div class="h-full rounded-full bg-neutral-900 transition-all duration-200" style="width:0%" data-role="bar"></div>' +
      "  </div>" +
      '  <ul class="mt-2.5 space-y-1 text-[11px] text-neutral-500" data-role="active"></ul>' +
      '  <p class="mt-2 hidden text-xs text-neutral-500" data-role="summary"></p>' +
      '  <div class="mt-2 hidden" data-role="failures">' +
      '    <p class="mb-1 text-xs font-medium text-red-600" data-role="failCount"></p>' +
      '    <ul class="max-h-24 space-y-0.5 overflow-y-auto text-[11px] text-neutral-500" data-role="failList"></ul>' +
      '    <button type="button" class="mt-2 w-full rounded-lg border border-neutral-200 py-1.5 text-xs font-medium hover:bg-neutral-50" data-role="retry">실패한 파일 다시 시도</button>' +
      "  </div>" +
      "</div>";
    document.body.appendChild(panel);

    panel.querySelectorAll("[data-role]").forEach(function (node) {
      el[node.getAttribute("data-role")] = node;
    });

    el.close.addEventListener("click", function () {
      // 올리는 도중에 닫으면 남은 대기열은 취소한다 (이미 올라간 건 그대로 둔다).
      state.queue = [];
      hide();
    });
    el.retry.addEventListener("click", retryFailures);
  }

  function hide() {
    if (panel) panel.classList.add("hidden");
  }

  function show() {
    ensurePanel();
    panel.classList.remove("hidden");
  }

  function render() {
    if (!panel) return;

    // 진행 중인 파일의 전송률까지 반영해야 큰 파일 하나를 올리는 동안에도 막대가 움직인다.
    var partial = 0;
    var activeNames = [];
    Object.keys(state.inFlight).forEach(function (id) {
      var entry = state.inFlight[id];
      partial += entry.percent / 100;
      activeNames.push(entry);
    });

    var ratio = state.total ? (state.completed + partial) / state.total : 0;
    var percent = Math.min(100, Math.round(ratio * 100));

    el.count.textContent = state.completed + " / " + state.total;
    el.percent.textContent = percent + "%";
    el.bar.style.width = percent + "%";

    el.active.innerHTML = "";
    activeNames.slice(0, 3).forEach(function (entry) {
      var li = document.createElement("li");
      li.className = "flex items-center justify-between gap-2";
      var name = document.createElement("span");
      name.className = "truncate";
      name.textContent = entry.name;
      var pct = document.createElement("span");
      pct.className = "shrink-0 tabular-nums";
      pct.textContent = entry.percent + "%";
      li.append(name, pct);
      el.active.appendChild(li);
    });

    renderFailures();
  }

  function renderFailures() {
    if (!state.failures.length) {
      el.failures.classList.add("hidden");
      return;
    }
    el.failures.classList.remove("hidden");
    el.failCount.textContent = state.failures.length + "개 실패";
    el.failList.innerHTML = "";
    state.failures.forEach(function (failure) {
      var li = document.createElement("li");
      li.className = "truncate";
      li.textContent = failure.name + " — " + failure.message;
      el.failList.appendChild(li);
    });
    // 서버가 "이 파일은 이래서 안 된다"고 알려준 건(용량 초과 등) 다시 시도해도 똑같다.
    el.retry.classList.toggle("hidden", !state.failures.some(function (f) { return f.item; }));
  }

  // --- 업로드 ---

  function uploadOne(item, onDone) {
    var form = new FormData();
    form.append("path", item.path);
    form.append("files", item.file, item.name);
    form.append("strip_metadata", config.stripMetadata ? "1" : "0");
    form.append("skip_duplicates", config.skipDuplicates ? "1" : "0");

    var xhr = new XMLHttpRequest();
    xhr.open("POST", config.url, true);
    xhr.setRequestHeader("X-Requested-With", "fetch");
    if (window.Ollim && window.Ollim.csrfToken) {
      xhr.setRequestHeader("X-CSRFToken", window.Ollim.csrfToken);
    }

    state.inFlight[item.id] = { name: item.label || item.name, percent: 0 };
    state.inFlightCount += 1;

    xhr.upload.onprogress = function (event) {
      if (!event.lengthComputable) return;
      var entry = state.inFlight[item.id];
      if (entry) entry.percent = Math.round((event.loaded / event.total) * 100);
      render();
    };

    function settle(failure) {
      delete state.inFlight[item.id];
      state.inFlightCount -= 1;
      state.completed += 1;
      if (failure) state.failures.push(failure);
      render();
      onDone();
    }

    xhr.onload = function () {
      var data = null;
      try {
        data = JSON.parse(xhr.responseText);
      } catch (e) {
        data = null;
      }

      if (xhr.status >= 200 && xhr.status < 300 && data && data.ok) {
        state.stored += data.stored || 0;
        state.duplicates += data.duplicates || 0;
        // 서버가 파일 단위로 돌려준 실패는 재시도 대상이 아니다 (같은 이유로 또 실패한다).
        (data.failed || []).forEach(function (f) {
          state.failures.push({ name: f.name, message: f.message, item: null });
        });
        settle(null);
        return;
      }

      var message =
        (data && data.error) ||
        (xhr.status === 413 ? "파일이 너무 큽니다" : "업로드 실패 (" + xhr.status + ")");
      settle({ name: item.name, message: message, item: xhr.status === 413 ? null : item });
    };

    xhr.onerror = function () {
      settle({ name: item.name, message: "네트워크 오류", item: item });
    };
    xhr.onabort = function () {
      settle({ name: item.name, message: "취소됨", item: item });
    };

    xhr.send(form);
  }

  function pump() {
    while (state.inFlightCount < CONCURRENCY && state.queue.length > 0) {
      uploadOne(state.queue.shift(), pump);
    }
    if (state.running && state.inFlightCount === 0 && state.queue.length === 0) {
      complete();
    }
  }

  function complete() {
    state.running = false;

    var parts = [];
    if (state.stored) parts.push(state.stored + "장 업로드 완료");
    if (state.duplicates) parts.push("중복 " + state.duplicates + "장 제외");
    el.title.textContent = state.failures.length ? "일부 실패" : "업로드 완료";
    el.summary.textContent = parts.join(" · ");
    el.summary.classList.toggle("hidden", !parts.length);
    el.active.innerHTML = "";

    // 실패가 있으면 사용자가 확인하고 재시도할 수 있게 화면을 그대로 둔다.
    if (!state.failures.length && state.stored + state.duplicates > 0) {
      setTimeout(function () {
        window.location.reload();
      }, 600);
    }
  }

  function retryFailures() {
    var retryable = state.failures.filter(function (f) { return f.item; });
    if (!retryable.length) return;

    state.failures = state.failures.filter(function (f) { return !f.item; });
    retryable.forEach(function (failure) {
      state.queue.push(failure.item);
      state.total += 1;
    });
    el.title.textContent = "업로드 중";
    el.summary.classList.add("hidden");
    state.running = true;
    show();
    render();
    pump();
  }

  function resetCounters() {
    // 새 업로드를 시작하는 시점(직전 회차가 끝나 있으면)에는 지난 결과를 지운다.
    state.total = 0;
    state.completed = 0;
    state.stored = 0;
    state.duplicates = 0;
    state.failures = [];
    if (panel) {
      el.title.textContent = "업로드 중";
      el.summary.classList.add("hidden");
    }
  }

  function joinPath(base, sub) {
    if (!base) return sub || "";
    if (!sub) return base;
    return base + "/" + sub;
  }

  /**
   * 큐에 올릴 항목을 만든다.
   *
   * subDir 는 "고른 폴더 안에서의 상대 폴더 경로"다. 폴더를 통째로 올리면 파일마다 이게 달라서,
   * 서버는 목적지 폴더 아래에 같은 구조를 그대로 다시 만든다 (save_upload 가 makedirs 한다).
   */
  function enqueue(file, destPath, subDir, label) {
    state.queue.push({
      id: nextId++,
      file: file,
      name: file.name || "file",
      label: label || file.name || "file",
      path: joinPath(destPath === undefined ? config.path : destPath, subDir),
    });
    state.total += 1;
  }

  function start() {
    state.running = true;
    show();
    render();
    pump();
  }

  function add(files, pathOverride) {
    var list = Array.prototype.slice.call(files || []);
    if (!list.length || !config.url) return;

    if (!state.running) resetCounters();

    list.forEach(function (file) {
      // <input webkitdirectory> 로 고른 파일은 "폴더명/하위/파일.jpg" 형태의 상대 경로를 들고 온다.
      // 그 경로를 그대로 살려야 내 컴퓨터의 폴더 구조가 드라이브에도 똑같이 만들어진다.
      var relative = file.webkitRelativePath || "";
      var subDir = relative ? relative.split("/").slice(0, -1).join("/") : "";
      enqueue(file, pathOverride, subDir, relative || file.name);
    });

    start();
  }

  // --- 폴더째 끌어다 놓기 ---
  //
  // DataTransfer.files 에는 폴더가 이름만 있는 빈 항목으로 들어와서, 그것만 보면 폴더를 끌어와도
  // 아무것도 안 올라간다. 폴더 안을 실제로 읽으려면 webkitGetAsEntry() 로 얻은 FileSystemEntry 를
  // 재귀적으로 훑어야 한다.

  function readAllEntries(reader) {
    // readEntries 는 한 번에 최대 100개만 준다. 빈 배열이 나올 때까지 반복해야 전부 읽힌다.
    return new Promise(function (resolve, reject) {
      var all = [];
      (function next() {
        reader.readEntries(function (batch) {
          if (!batch.length) return resolve(all);
          all = all.concat(batch);
          next();
        }, reject);
      })();
    });
  }

  function walkEntry(entry, prefix, out) {
    if (!entry) return Promise.resolve();

    if (entry.isFile) {
      return new Promise(function (resolve) {
        entry.file(function (file) {
          out.push({ file: file, subDir: prefix });
          resolve();
        }, resolve); // 읽을 수 없는 파일 하나 때문에 나머지가 멈추면 안 된다.
      });
    }

    if (entry.isDirectory) {
      var childPrefix = prefix ? prefix + "/" + entry.name : entry.name;
      return readAllEntries(entry.createReader())
        .then(function (children) {
          return children.reduce(function (chain, child) {
            return chain.then(function () { return walkEntry(child, childPrefix, out); });
          }, Promise.resolve());
        })
        .catch(function () {});
    }

    return Promise.resolve();
  }

  /**
   * 끌어다 놓은 것(파일/폴더 섞여 있어도 됨)을 전부 큐에 넣는다.
   * 폴더 구조는 그대로 유지된다.
   */
  function addDropped(dataTransfer, destPath) {
    if (!config.url || !dataTransfer) return;

    var items = dataTransfer.items;
    var entries = [];
    if (items && items.length && typeof items[0].webkitGetAsEntry === "function") {
      for (var i = 0; i < items.length; i++) {
        if (items[i].kind !== "file") continue;
        var entry = items[i].webkitGetAsEntry();
        if (entry) entries.push(entry);
      }
    }

    // 폴더를 읽을 수 없는 환경이면 예전처럼 파일 목록만 올린다.
    if (!entries.length) {
      add(dataTransfer.files, destPath);
      return;
    }

    var collected = [];
    entries
      .reduce(function (chain, entry) {
        // 최상위 파일은 접두어 없이, 최상위 폴더는 자기 이름부터 경로가 시작된다.
        return chain.then(function () { return walkEntry(entry, "", collected); });
      }, Promise.resolve())
      .then(function () {
        if (!collected.length) return;
        if (!state.running) resetCounters();
        collected.forEach(function (item) {
          enqueue(item.file, destPath, item.subDir,
                  item.subDir ? item.subDir + "/" + item.file.name : item.file.name);
        });
        start();
      });
  }

  // --- 붙여넣기 업로드 ---

  function timestampName(file) {
    // 클립보드 이미지는 이름이 전부 "image.png" 라 목록에서 구분이 안 된다. 시각을 붙여준다.
    var now = new Date();
    var pad = function (n) { return String(n).padStart(2, "0"); };
    var stamp =
      now.getFullYear() +
      pad(now.getMonth() + 1) +
      pad(now.getDate()) +
      "-" +
      pad(now.getHours()) +
      pad(now.getMinutes()) +
      pad(now.getSeconds());
    var ext = (file.type.split("/")[1] || "png").replace("jpeg", "jpg");
    return "붙여넣기-" + stamp + "." + ext;
  }

  document.addEventListener("paste", function (event) {
    if (!config.url || !event.clipboardData) return;

    // 입력창에 붙여넣는 중이면 가로채지 않는다.
    var target = event.target;
    if (target && (target.isContentEditable || /^(input|textarea|select)$/i.test(target.tagName))) return;

    var files = Array.prototype.slice.call(event.clipboardData.files || []);
    if (!files.length) return;

    event.preventDefault();
    if (!state.running) resetCounters();
    files.forEach(function (file) {
      // 클립보드 이미지는 전부 이름이 "image.png" 라 목록에서 구분이 안 된다. 시각을 붙여준다.
      var name = file.name && file.name !== "image.png" ? file.name : timestampName(file);
      state.queue.push({ id: nextId++, file: file, name: name, label: name, path: config.path });
      state.total += 1;
    });
    start();
  });

  window.addEventListener("beforeunload", function (event) {
    if (!state.running) return;
    event.preventDefault();
    event.returnValue = "";
  });

  window.OllimUpload = {
    configure: function (options) {
      Object.assign(config, options || {});
    },
    setOption: function (key, value) {
      config[key] = value;
    },
    add: add,
    addDropped: addDropped,
  };
})();
