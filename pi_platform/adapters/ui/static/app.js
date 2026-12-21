/* Project Intelligence UI — vanilla browser JavaScript.
 *
 * Consumes only the ten documented UI API operations (§44.3). No bundler, no
 * module loader, no Node.js at runtime. The access token is optional: when the
 * deployment requires one the operator pastes it once and it is kept in memory.
 */
"use strict";

var API = "/api/v1";
var accessToken = "";

function headers(extra) {
  var result = { "Content-Type": "application/json" };
  if (accessToken) { result.Authorization = "Bearer " + accessToken; }
  if (extra) { Object.keys(extra).forEach(function (k) { result[k] = extra[k]; }); }
  return result;
}

function show(id, value) {
  var node = document.getElementById(id);
  if (node) { node.textContent = typeof value === "string" ? value : JSON.stringify(value, null, 2); }
}

function call(method, path, body) {
  var init = { method: method, headers: headers() };
  if (body !== undefined) { init.body = JSON.stringify(body); }
  return fetch(path, init).then(function (response) {
    return response.text().then(function (text) {
      var parsed = text;
      try { parsed = JSON.parse(text); } catch (err) { /* keep raw text */ }
      if (!response.ok) {
        var message = parsed && parsed.error;
        if (response.status === 503 && message === 'runtime-not-ready') {
          throw new Error(path === API + '/wiki'
            ? 'Wiki is temporarily unavailable during workspace synchronization. Try again shortly.'
            : 'Project search is unavailable. Check Local index for progress and try again when the index is ready.');
        }
        if (message && typeof message === 'object') { message = message.message; }
        throw new Error((typeof message === 'string' ? message : 'The request could not be completed') + ' (HTTP ' + response.status + ')');
      }
      return parsed;
    });
  });
}

function formatAutomaticExport(report) {
  if (!report || report.state === 'off') {
    return 'Automatic Git export is off. Use Preview Git export to share.';
  }
  if (report.state === 'published') {
    var count = report.changed_file_count || 0;
    return 'Git export ' + (count ? 'wrote ' + count + ' files.' : 'is already up to date.') +
      ' Snapshot: project-knowledge/manifests/portable-v2.json (' +
      (report.vectors ? 'embeddings included' : 'text and indexes only') + '). Commit and push any changes separately.' +
      (report.sourceCoverage ? ' Skipped sources: ' + report.sourceCoverage.skipped + '.' : '');
  }
  var messages = {
    'approval-expired': 'Automatic Git export approval expired. Save Sharing preferences again to renew it, or use Preview Git export.',
    'pending-review': 'The snapshot still needs review. Use Preview Git export and Write reviewed Git files.',
    'no-exportable-sources': 'No source content passed the Git export policy.',
    'blocked-by-skips': 'Git export requires a complete index. See Diagnostics for skipped sources.'
  };
  return messages[report.state] || 'Automatic Git export failed. Use Preview Git export to check the current snapshot.';
}

function formatResult(targetId, result) {
  if (targetId === 'knowledge-sync-result' && result && typeof result === 'object') {
    var report = result.result || result;
    if (report.state === 'requires-reindex') {
      return 'The local snapshot cannot restore a complete index. Use Update local index to process missing data.' +
        (report.searchReady ? ' Your current search is still available.' : '');
    }
    if (report.state === 'portable-restored') {
      return 'Saved index restored. This operation reused existing sources and embeddings.';
    }
    if (report.state === 'no-exportable-sources') {
      return 'No independently safe export context is available.\nLocal search and MCP keep the complete context. Update the local index after enabling sharing.' +
        (report.cleanupRequired ? '\nPreviously generated files need owner-reviewed cleanup before sharing.' : '');
    }
    if (report.stagingId) {
      return (report.state === 'published' ? 'Safe Git files published. Commit and push when you are ready.' : 'Safe export ready for your review.') +
        '\n' + report.sources + ' complete sources · ' + (report.safeContextCount || 0) + ' safe text fragments · ' + (report.excludedSourceCount || 0) + ' sources kept fully or partly local · ' +
        (report.fileCount || 0) + ' text files · ' + ((report.totalBytes || 0) / 1048576).toFixed(2) + ' MiB' +
        (report.reusedBytes ? '\n' + (report.reusedBytes / 1048576).toFixed(2) + ' MiB reused from existing Git files.' : '') +
        (report.cleanupPending ? '\nSome obsolete generated files could not be removed yet.' : '') +
        (report.sourceCoverage ? '\n' + report.sourceCoverage.skipped + ' skipped sources are outside this snapshot.' : '') +
        (report.changedPaths && report.changedPaths.length ? '\nChanged files:\n' + report.changedPaths.join('\n') : '\nNo file changes.');
    }
    if (typeof report.share_enabled === 'boolean') {
      return 'Sharing preferences saved. Safe Git export is ' + (report.share_enabled ? 'enabled.' : 'disabled.') +
        '\nAutomatic export is ' + (report.post_reindex_export ? 'enabled for the approved session.' : 'off.');
    }
    if (report.state === 'source-review-saved') { return 'Classification saved for ' + (report.reviewedCount || 1) + ' file(s): ' + report.classification + '.'; }
    if ('new_vectors' in report || 'source_parse_misses' in report) {
      var skipped = report.source_coverage && report.source_coverage.skipped;
      return 'Local index update completed.\n' + (report.source_parse_misses || 0) + ' sources processed · ' +
        (report.source_parse_hits || 0) + ' reused · ' + (report.new_vectors || 0) + ' new embeddings.' +
        (skipped ? '\n' + skipped + ' sources skipped. See Diagnostics and project version.' : '') +
        '\n' + formatAutomaticExport(report.portable_export);
    }
    return report.message || 'Processing project knowledge…';
  }
  if (targetId === "wiki-result" && result.documents) {
    return result.documents.length ? result.documents.map(function (doc) {
      return doc.path + "\n\n" + doc.text;
    }).join("\n\n────────────────\n\n") : "No matching curated Wiki pages. Ask your MCP agent to create reviewed pages from project evidence.";
  }
  if ((targetId === "query-result" || targetId === "generated-answer-result") && result.results) {
    var evidence = result.results.length ? result.results.slice(0, 10).map(function (hit, i) {
      var meta = hit.metadata || {};
      return "[" + (i + 1) + "] " + (meta.sourcePath || meta.documentId || hit.chunkId) +
        (meta.page ? " · page " + meta.page : "") +
        " · score " + hit.score + "\n" + (hit.snippet || "");
    }).join("\n\n") : "No matching evidence. Check indexing status or try a more specific question.";
    var answer = result.answer ? "Answer (generated from retrieved evidence):\n" + result.answer + "\n\nSources:\n" : "";
    var explanation = result.explanations ? "\n\n" + result.explanations.join("\n") : "";
    var previous = result.serving_version && result.serving_version.stale
      ? "Showing results from the previous published index while an update is pending.\n\n" : "";
    if (targetId === "generated-answer-result" && !result.answer) {
      return previous + "No generated answer. Search evidence is available below." + explanation + "\n\nRetrieved sources:\n" + evidence;
    }
    return previous + answer + evidence + explanation;
  }
  return result;
}

function run(targetId, action) {
  show(targetId, targetId === "query-result" ? "Searching project evidence… If chat is enabled, a local model can take several minutes to generate an answer (up to 10 minutes)." : "working…");
  return action().then(function (result) {
    show(targetId, formatResult(targetId, result));
  }).catch(function (error) {
    show(targetId, error.message);
  });
}

function bindButton(buttonId, targetId, action) {
  var button = document.getElementById(buttonId);
  if (!button) { return; }
  button.addEventListener("click", function () { run(targetId, action); });
}

document.addEventListener("DOMContentLoaded", function () {
  if (window.location && window.location.protocol === 'file:') {
    document.body.setAttribute('data-file-preview', 'true');
    show('deployment-status', 'Read-only design preview. Open the ProjectExpert service URL to use buttons and fields.');
    show('active-mode', 'Preview only — no runtime connected');
    show('bootstrap-status', 'Open the running application to check index readiness.');
    show('runtime-help', 'GPU selection belongs to the running server, not this design preview.');
    show('source-encoding-result', 'Encoding rules can be edited in the running application.');
    document.getElementById('preview-live-link').hidden = false;
    if (document.querySelectorAll) {
      document.querySelectorAll('button, input, select').forEach(function (control) { control.disabled = true; });
    }
    return;
  }
  call('GET', API + '/ui-version').then(function (identity) {
    show('deployment-status', identity.knowledge_operations === false ?
      'Current UI loaded; knowledge operations are not configured. Start the application through the platform launcher.' : identity.ui_contract === 'knowledge-sync/2' ?
      'Connected · knowledge workflow · build ' + identity.ui_build.slice(0, 10) :
      'Older application detected. Update the application image and deployment kit to use the current knowledge workflow.');
  }).catch(function () {
    show('deployment-status', 'This server does not identify the current UI build. Update its application image and deployment kit; a browser refresh cannot install new application code.');
  });
  var reloadProtected = [];
  var tokenField = document.getElementById("access-token");
  function showAdministratorControls(allowed) {
    ["admin-nav", "index-admin-actions", "settings"].forEach(function (id) {
      document.getElementById(id).hidden = !allowed;
    });
    if (!allowed) { document.getElementById("generate-answer-button").hidden = true; }
    if (allowed) { reloadProtected.forEach(function (reload) { reload(); }); }
  }
  if (tokenField) {
    document.getElementById("api-access-form").addEventListener("submit", function (event) {
      event.preventDefault();
      accessToken = tokenField.value;
      call("GET", API + "/auth-status").then(function (auth) {
        if (!auth.admin_access) { throw new Error("Invalid administrator token or insufficient access."); }
        tokenField.value = "";
        document.getElementById("api-access-panel").hidden = true;
        showAdministratorControls(true);
        refreshBootstrapStatus();
      }).catch(function (error) {
        accessToken = "";
        showAdministratorControls(false);
        show("access-token-help", error.message);
      });
    });
    call("GET", API + "/auth-status").then(function (auth) {
      tokenField.disabled = !auth.token_required;
      document.getElementById('api-access-panel').hidden = !auth.token_required;
      var admin = Boolean(auth.admin_access ?? auth.local_owner_access);
      document.getElementById('local-access-notice').hidden = auth.token_required || !admin;
      show("access-token-help", auth.token_required ?
        "Search and browsing are available. Enter PI_UI_TOKEN to unlock administrator actions for this tab." :
        "No API token required.");
      showAdministratorControls(admin);
    }).catch(function (error) {
      showAdministratorControls(false);
      document.getElementById('api-access-panel').hidden = false;
      show("access-token-help", error.message);
    });
  }

  bindButton("sources-button", "sources-result", function () { return call("GET", API + "/sources"); });
  bindButton("version-button", "version-result", function () { return call("GET", API + "/project-version"); });
  bindButton("indexing-button", "indexing-result", function () { return call("GET", API + "/indexing-status"); });
  bindButton("knowledge-button", "knowledge-result", function () { return call("GET", API + "/knowledge-status"); });

  bindButton("generate-answer-button", "generated-answer-result", function () {
    return call("POST", API + "/query", { text: document.getElementById("query-text").value, top_k: 10 });
  });

  var queryForm = document.getElementById("query-form");
  queryForm.addEventListener("submit", function (event) {
    event.preventDefault();
    run("query-result", function () {
      return call("POST", API + "/retrieve", { text: document.getElementById("query-text").value, top_k: 10 });
    });
  });

  var graphForm = document.getElementById("graph-form");
  graphForm.addEventListener("submit", function (event) {
    event.preventDefault();
    run("graph-result", function () {
      return call("POST", API + "/graph", { entity: document.getElementById("graph-entity").value, depth: 1 });
    });
  });

  var wikiForm = document.getElementById("wiki-form");
  wikiForm.addEventListener("submit", function (event) {
    event.preventDefault();
    run("wiki-result", function () {
      return call("POST", API + "/wiki", { query: document.getElementById("wiki-query").value });
    });
  });

  var materializeForm = document.getElementById("materialize-form");
  materializeForm.addEventListener("submit", function (event) {
    event.preventDefault();
    var token = document.getElementById("approval-token").value.trim();
    run("materialize-result", function () {
      return call("POST", API + "/materialize", {approval_token: token});
    });
  });

  var delegationForm = document.getElementById("delegation-form");
  delegationForm.addEventListener("submit", function (event) {
    event.preventDefault();
    run("delegation-result", function () {
      return call("POST", API + "/agent-delegation", {
        task: document.getElementById("delegation-task").value,
        target: document.getElementById("delegation-target").value || undefined
      });
    });
  });

  function indexMessage(status) {
    var retrieval = status.indexes && status.indexes.retrieval || {};
    var progress = retrieval.indexing_progress || {};
    var hydration = status.hydration || {};
    var sourceStage = (progress.stages || []).find(function (stage) { return stage.stage === 'sources'; });
    var coverage = retrieval.source_coverage || {};
    if (retrieval.portable_catchup) {
      var pending = retrieval.portable_catchup;
      var activity = hydration.in_progress ? 'Updating the index' : 'Full index update pending';
      return 'Imported knowledge is searchable. ' + activity + ' · ' +
        pending.pending_sources + ' sources and ' + pending.pending_vectors + ' imported embeddings pending.';
    }
    if (status.ready) {
      var wikiCount = retrieval.indexed_wiki_pages || 0;
      return coverage.skipped
        ? 'Search is ready. ' + coverage.indexed + ' of ' + coverage.eligible + ' sources indexed. ' +
          coverage.skipped + ' skipped. See Diagnostics for details. Curated Wiki pages indexed: ' + wikiCount + '.'
        : typeof coverage.indexed === 'number' ? 'Search is ready. Sources indexed: ' + coverage.indexed +
          '. Curated Wiki pages indexed: ' + wikiCount + '.' : 'Local search is ready.';
    }
    if (hydration.in_progress) {
      var labels = {sources: 'Reading files', projection: 'Preparing searchable text',
        exact: 'Building exact search', graph: 'Building the knowledge graph',
        embedding: 'Reusing or creating embeddings', sparse: 'Building keyword search', publish: 'Validating and publishing the index'};
      var stage = (progress.stages || []).find(function (item) { return item.stage === progress.active_stage; });
      if (progress.state === 'running' && stage) {
        var lanes = stage.stage === 'embedding' ? progress.embedding_lanes : null;
        var pdf = stage.stage === 'sources' ? progress.pdf_admission : null;
        return (labels[stage.stage] || 'Building the index') +
          (stage.total_items ? ' · ' + stage.completed_items + ' / ' + stage.total_items : '') +
          (lanes && lanes.media_total ? ' · Images ' + lanes.media_completed + ' / ' + lanes.media_total +
            (lanes.image_eta_seconds === null ? '' : ' · about ' + Math.ceil(lanes.image_eta_seconds / 60) + ' min remaining for images') : '') +
          (pdf ? ' · PDF workers ' + pdf.pdf_workers + ' × ' + pdf.pdf_threads_per_worker +
            (pdf.pdf_memory_limited ? ' (memory limited)' : '') : '') +
          (sourceStage && sourceStage.failed_items ? ' · ' + sourceStage.failed_items + ' source errors' : '');
      }
      return progress.state === 'published' ? 'Finalizing the index and checking Git export…' : 'Preparing the workspace for indexing…';
    }
    return hydration.reason || 'Local search is unavailable. See Diagnostics for status.';
  }

  function renderIndexStatus(status) {
    show('bootstrap-status', indexMessage(status));
    var retrieval = status.indexes && status.indexes.retrieval || {};
    var attention = status.ready ? Boolean(retrieval.source_coverage && retrieval.source_coverage.skipped) :
      Boolean(status.hydration && !status.hydration.in_progress);
    document.getElementById('bootstrap-status').setAttribute('data-attention', String(attention));
  }

  function refreshEmbeddingRetryStatus() {
    var output = document.getElementById('embedding-retry-status');
    if (!output) { return; }
    call('GET', API + '/admin/knowledge/status').then(function (status) {
      var retry = status.indexRetry;
      output.hidden = !retry || retry.kind !== 'embedding-endpoint';
      if (output.hidden) { return; }
      show(output.id, 'Embedding endpoint · ' + retry.operation + ' · ' + retry.reason +
        ' · attempt ' + retry.attempts +
        (retry.retry_at ? ' · next retry ' + new Date(retry.retry_at * 1000).toLocaleTimeString() :
          ' · verify the runtime, then choose Reindex'));
    }).catch(function () { output.hidden = true; });
  }

  var pauseButton = document.getElementById('index-pause-button');
  var indexingControl;
  var pauseSubmitting = false;
  function showIndexingControl(state) {
    indexingControl = state;
    pauseButton.disabled = pauseSubmitting;
    pauseButton.textContent = state.paused ? 'Unpause' : 'Pause';
    show('index-pause-status', state.draining ? 'Pausing after active work reaches a checkpoint…' :
      state.paused ? 'Background indexing is paused.' : '');
  }
  function refreshIndexingControl() {
    if (!pauseSubmitting) {
      call('GET', API + '/admin/indexing').then(function (state) {
        if (!pauseSubmitting) { showIndexingControl(state); }
      }).catch(function () { pauseButton.disabled = true; });
    }
  }
  pauseButton.addEventListener('click', function () {
    if (!indexingControl || pauseSubmitting) { return; }
    pauseSubmitting = pauseButton.disabled = true;
    call('PUT', API + '/admin/indexing', {paused: !indexingControl.paused}).then(function (state) {
      pauseSubmitting = false;
      showIndexingControl(state);
    }).catch(function (error) {
      pauseSubmitting = pauseButton.disabled = false;
      show('index-pause-status', error.message);
    });
  });
  var masks = document.getElementById('source-exclusion-masks');
  var saveMasks = document.getElementById('source-exclusions-save');
  var resetMasks = document.getElementById('source-exclusions-reset');
  var defaultMasks = [];
  reloadProtected.push(function () {
    refreshIndexingControl();
    call('GET', API + '/admin/source-exclusions').then(function (state) {
      masks.value = state.patterns.join('\n');
      defaultMasks = state.defaults;
      saveMasks.disabled = resetMasks.disabled = false;
    }).catch(function (error) {
      saveMasks.disabled = resetMasks.disabled = true;
      show('source-exclusions-status', error.message);
    });
  });
  resetMasks.addEventListener('click', function () { masks.value = defaultMasks.join('\n'); });
  document.getElementById('source-exclusions-form').addEventListener('submit', function (event) {
    event.preventDefault();
    saveMasks.disabled = true;
    call('PUT', API + '/admin/source-exclusions', {
      patterns: masks.value.split(/\r?\n/).map(function (mask) { return mask.trim(); }).filter(Boolean)
    }).then(function (state) {
      masks.value = state.patterns.join('\n');
      show('source-exclusions-status', 'Saved. The next index update applies these masks.');
    }).catch(function (error) {
      show('source-exclusions-status', error.message);
    }).finally(function () { saveMasks.disabled = false; });
  });

  function refreshBootstrapStatus() {
    var restoreButton = document.getElementById('knowledge-restore-button');
    if (restoreButton && restoreButton.getClientRects().length) {
      refreshEmbeddingRetryStatus();
      refreshIndexingControl();
    }
    call("GET", API + "/indexing-status").then(function (status) {
      renderIndexStatus(status);
      var retrieval = status.indexes && status.indexes.retrieval;
      var execution = retrieval && retrieval.execution;
      show("active-mode", execution ? "Embedding device: " + execution.mode +
        (execution.devices && execution.devices.length ? " (" + execution.devices.join(" + ") + ")" : "") :
        "Embedding device pending");
      show("active-mode-detail", execution && execution.backend ? ("Backend: " + execution.backend + " · " +
        (!status.ready ? "Index refresh in progress or failed; details below. " : "") +
        (execution.device ? "Device: " + execution.device + " · " : "") +
        (execution.document_pool ? (
          execution.document_pool.state === "calibrating" ? "Comparing document throughput. " :
          execution.document_pool.state === "single" ? "Document worker: " + execution.document_pool.devices.join(", ") + ". " :
          execution.document_pool.reason ? execution.document_pool.reason + ". " : "") : "") +
        execution.reason +
        (execution.requested_device === "auto" ? " Requested: Auto. " + (execution.rejected || []).map(function (item) { return item.backend + ": " + item.reason; }).join("; ") : "") +
        " Source: " + execution.source + ". Scope: embedding inference; chat model hardware is managed by its provider.") :
        execution ? "" : "Waiting for an embedding runtime. Auto is a request, not a device.");
    }).catch(function (error) {
      show("bootstrap-status", String(error));
    });
  }
  refreshBootstrapStatus();
  window.setInterval(refreshBootstrapStatus, 3000);

  // ---- Optional server-side chat connection ----------------------------
  var chatForm = document.getElementById("chat-form");
  if (chatForm) {
    function chatHelp() {
      show("chat-help", document.getElementById("chat-provider").value === "anthropic" ?
        "Anthropic: use https://api.anthropic.com/v1, an available Claude model ID and an Anthropic API key. A Claude Code login/subscription is not an API endpoint or API key." :
        "LM Studio: start its server and load a chat model. From Docker use http://host.docker.internal:1234/v1 and the exact loaded model ID. The server must accept connections from Docker. For another server enter its OpenAI-compatible /v1 base URL. This is a chat model, separate from Gemma embeddings.");
    }
    function fillChat(settings) {
      document.getElementById("generate-answer-button").hidden = !settings.enabled;
      document.getElementById("chat-enabled").checked = settings.enabled;
      document.getElementById("chat-provider").value = settings.provider;
      document.getElementById("chat-base-url").value = settings.base_url;
      document.getElementById("chat-model").value = settings.model;
      document.getElementById("chat-share-context").checked = settings.share_context;
      document.getElementById("chat-key").value = "";
      document.getElementById("chat-clear-key").checked = false;
      show("chat-status", (settings.enabled ? "Generated answers enabled" : "Search only; chat disabled") +
        ". Saved on server; no restart required. Provider key: " + (settings.api_key_set ? "saved (hidden)" : "not set") +
        ". Test the saved connection to verify availability.");
      chatHelp();
    }
    function loadChat() {
      return call("GET", API + "/admin/chat").then(fillChat).catch(function (error) { show("chat-status", error.message); });
    }
    reloadProtected.push(loadChat);
    document.getElementById("chat-provider").addEventListener("change", chatHelp);
    chatForm.addEventListener("submit", function (event) {
      event.preventDefault();
      var saveButton = document.getElementById("chat-save");
      saveButton.disabled = true;
      show("chat-status", "Saving server configuration…");
      call("PUT", API + "/admin/chat", {
        enabled: Boolean(document.getElementById("chat-enabled").checked),
        provider: document.getElementById("chat-provider").value,
        base_url: document.getElementById("chat-base-url").value,
        model: document.getElementById("chat-model").value,
        api_key: document.getElementById("chat-key").value,
        clear_api_key: Boolean(document.getElementById("chat-clear-key").checked),
        share_context: Boolean(document.getElementById("chat-share-context").checked)
      }).then(fillChat).catch(function (error) {
        show("chat-status", error.message);
      }).then(function () { saveButton.disabled = false; });
    });
    document.getElementById("chat-test").addEventListener("click", function () {
      var button = document.getElementById("chat-test");
      button.disabled = true;
      run("chat-status", function () { return call("POST", API + "/admin/chat/test", {}); }).then(function () { button.disabled = false; });
    });
  }

  // ---- First-start wizard and observable indexing jobs -----------------
  function pause() { return new Promise(function (resolve) { window.setTimeout(resolve, 1000); }); }
  function waitForIndex(deadline) {
    return call("GET", API + "/indexing-status").then(function (status) {
      renderIndexStatus(status);
      if (status.ready) { return { status: "completed", message: "Search index ready", indexes: status.indexes }; }
      if (!status.hydration.in_progress) { throw new Error(status.hydration.reason || "Indexing failed; inspect container logs."); }
      if (Date.now() > deadline) { throw new Error("Indexing still running. Check indexing status and container logs."); }
      return pause().then(function () { return waitForIndex(deadline); });
    });
  }
  function waitForJob(jobId, deadline, targetId) {
    return call("GET", API + "/admin/jobs/" + encodeURIComponent(jobId)).then(function (job) {
      show(targetId || 'wizard-result', formatResult(targetId || 'wizard-result', job));
      if (job.status === "failed") { throw new Error(job.message); }
      if (job.status === "completed") { return job; }
      if (Date.now() > deadline) { throw new Error("Job still running. Check indexing status and container logs."); }
      return pause().then(function () { return waitForJob(jobId, deadline, targetId); });
    });
  }
  function indexAction(action) {
    var buttons = [document.getElementById("wizard-submit-button"), document.getElementById("admin-reindex-button")];
    var output = document.getElementById("wizard-result");
    buttons.forEach(function (button) { button.disabled = true; });
    output.setAttribute("aria-busy", "true");
    return run("wizard-result", action).then(function () {
      output.setAttribute("aria-busy", "false");
      buttons.forEach(function (button) { button.disabled = false; });
      refreshBootstrapStatus();
    });
  }
  var knowledgeProposal = null;
  function knowledgeJob(operation, payload) {
    var button = document.getElementById('knowledge-publish-button');
    button.hidden = true;
    return call('POST', API + '/admin/knowledge/' + operation, payload || {}).then(function (job) {
      return waitForJob(job.job_id, Date.now() + 30 * 60 * 1000, 'knowledge-sync-result');
    }).then(function (job) {
      show('knowledge-sync-result', formatResult('knowledge-sync-result', job));
      knowledgeProposal = job.result && job.result.stagingId ? job.result : null;
      button.hidden = !knowledgeProposal || operation === 'publish';
      refreshBootstrapStatus();
      return job;
    });
  }
  function knowledgeAction(operation, payload) {
    var buttons = ['admin-reindex-button', 'knowledge-restore-button', 'knowledge-export-button', 'knowledge-publish-button'];
    buttons.forEach(function (id) { document.getElementById(id).disabled = true; });
    var output = document.getElementById('knowledge-sync-result');
    output.setAttribute('aria-busy', 'true');
    return run('knowledge-sync-result', function () { return knowledgeJob(operation, payload); }).then(function () {
      output.setAttribute('aria-busy', 'false');
      buttons.forEach(function (id) { document.getElementById(id).disabled = false; });
    });
  }
  function loadKnowledgeSettings() {
    return call('GET', API + '/admin/knowledge/settings').then(function (settings) {
      document.getElementById('knowledge-share').checked = settings.share_enabled;
      document.getElementById('knowledge-auto').checked = settings.post_reindex_export;
      document.getElementById('knowledge-vectors').checked = settings.include_vectors;
    }).catch(function (error) { show('knowledge-sync-result', error.message); });
  }
  if (document.getElementById('knowledge-export-button')) {
    reloadProtected.push(loadKnowledgeSettings);
    document.getElementById('knowledge-restore-button').addEventListener('click', function () {
      var interrupt = window.confirm('Interrupt active indexing if needed to restore the saved index? Choose Cancel to let indexing finish first.');
      knowledgeAction('restore', {interrupt: interrupt});
    });
    document.getElementById('knowledge-export-button').addEventListener('click', function () {
      knowledgeAction('export');
    });
    document.getElementById('knowledge-save').addEventListener('click', function () {
      run('knowledge-sync-result', function () {
        return call('PUT', API + '/admin/knowledge/settings', {
          share_enabled: document.getElementById('knowledge-share').checked,
          post_reindex_export: document.getElementById('knowledge-auto').checked,
          include_vectors: document.getElementById('knowledge-vectors').checked
        });
      });
    });
    document.getElementById('knowledge-publish-button').addEventListener('click', function () {
      if (!knowledgeProposal) { return; }
      knowledgeAction('publish', {
        stagingId: knowledgeProposal.stagingId, snapshotId: knowledgeProposal.snapshotId
      });
    });
  }
  var wizardForm = document.getElementById("wizard-form");
  if (wizardForm) {
    var runtimeCaps = null;
    var savedRuntimeSettings = null;
    function fillDevices(selected) {
      if (!runtimeCaps || !runtimeCaps.devices) { return; }
      var model = document.getElementById("embedding-model-select").value;
      var devices = runtimeCaps.devices[model] || ["auto", "cpu"];
      var select = document.getElementById("embedding-device-select");
      select.innerHTML = "";
      var labels = {auto:"Auto (measure available devices)",cpu:"CPU",vulkan:"GPU / Vulkan",cuda:"GPU / CUDA",mps:"GPU / Apple Metal"};
      devices.forEach(function (device) { select.add(new Option(labels[device], device)); });
      select.value = devices.indexOf(selected) >= 0 ? selected : "auto";
      select.disabled = model === 'gemma' && !runtimeCaps.managed_control;
      if (select.disabled) {
        show('runtime-help', 'This external embedding runtime is controlled by the host launcher. To change hardware, change the host deployment settings and restart.');
      } else {
        show('runtime-help', runtimeCaps.message || 'Apply saves settings and updates the local index.');
      }
    }
    document.getElementById("embedding-model-select").addEventListener("change", function () { fillDevices("auto"); });
    function loadRuntimeSettings() {
      return call("GET", API + "/admin/runtime").then(function (caps) {
        runtimeCaps = caps;
        var select = document.getElementById("embedding-model-select");
        if (caps.models) {
          select.innerHTML = "";
          caps.models.forEach(function (model) { select.add(new Option(model.label, model.value)); });
          document.getElementById("embedding-model-field").hidden = caps.models.length === 1;
        }
        show("runtime-help", caps.message || "Apply saves server settings and rebuilds the index.");
        return call("GET", API + "/admin/retrieval");
      }).then(function (settings) {
      savedRuntimeSettings = settings;
      var select = document.getElementById("embedding-model-select");
      select.value = settings.embedding_model_alias;
      fillDevices(settings.device);
      document.getElementById("docling-enabled-checkbox").checked = settings.document_processing_enabled;
      show("wizard-result", 'Model preferences loaded. Apply to update the local index.');
      }).catch(function (error) { show("wizard-result", error.message); });
    }
    var encodingRules = document.getElementById('source-encoding-rules');
    var encodingChoices = [];
    var encodingPolicy = null;
    function addEncodingRule(rule) {
      var row = document.createElement('p');
      row.className = 'source-review-fields';
      var pattern = document.createElement('input');
      pattern.type = 'text';
      pattern.setAttribute('aria-label', 'Repository file pattern');
      pattern.placeholder = 'Repository file pattern';
      pattern.value = rule.pattern || '';
      var encoding = document.createElement('select');
      encoding.setAttribute('aria-label', 'Fallback encoding');
      encoding.add(new Option('Choose encoding', ''));
      encodingChoices.forEach(function (name) { encoding.add(new Option(name, name)); });
      if (rule.encoding && encodingChoices.indexOf(rule.encoding) < 0) {
        encoding.add(new Option(rule.encoding, rule.encoding));
      }
      encoding.value = rule.encoding || '';
      pattern.addEventListener('input', function () { rule.pattern = pattern.value.trim(); });
      encoding.addEventListener('change', function () { rule.encoding = encoding.value; });
      var remove = document.createElement('button');
      remove.type = 'button';
      remove.textContent = 'Remove rule';
      remove.addEventListener('click', function () {
        encodingPolicy.rules.splice(encodingPolicy.rules.indexOf(rule), 1);
        row.remove();
      });
      row.appendChild(pattern);
      row.appendChild(encoding);
      row.appendChild(remove);
      encodingRules.appendChild(row);
    }
    var encodingAdd = document.getElementById('source-encoding-add');
    var encodingActions = [encodingAdd, document.getElementById('source-encoding-preview'),
      document.getElementById('source-encoding-save')];
    encodingAdd.addEventListener('click', function () {
      if (!encodingPolicy || encodingPolicy.rules.length >= 256) return;
      var rule = {pattern: '', encoding: ''};
      encodingPolicy.rules.push(rule);
      addEncodingRule(rule);
    });
    function loadSourceEncodings() {
      encodingActions.forEach(function (button) { button.disabled = true; });
      show('source-encoding-result', 'Loading encoding rules…');
      return call('GET', API + '/admin/source-encodings').then(function (data) {
        encodingPolicy = data.policy;
        encodingPolicy.rules = encodingPolicy.rules || [];
        encodingChoices = data.encodings || [];
        encodingRules.textContent = '';
        encodingPolicy.rules.forEach(addEncodingRule);
        encodingActions.forEach(function (button) { button.disabled = false; });
        show('source-encoding-result', data.retry
          ? 'The last indexing attempt needs attention. Review encoding rules, then update the local index.'
          : '');
      }).catch(function (error) { show('source-encoding-result', 'Encoding rules unavailable. ' + error.message); });
    }
    ['preview', 'save'].forEach(function (action) {
      document.getElementById('source-encoding-' + action).addEventListener('click', function () {
        if (!encodingPolicy) return;
        if (encodingPolicy.rules.some(function (rule) { return !rule.pattern || !rule.encoding; })) {
          show('source-encoding-result', 'Enter a file pattern and choose an encoding for each rule.');
          return;
        }
        show('source-encoding-result', 'Checking source encodings…');
        call(action === 'save' ? 'PUT' : 'POST', API + '/admin/source-encodings', encodingPolicy)
          .then(function (data) {
            show('source-encoding-result', data.decoded + ' of ' + data.matched + ' matching files decoded. ' +
              data.failed + ' failed. ' + (data.saved ? 'Rules saved. Update the local index to apply them.' : 'Review the result before saving.'));
          })
          .catch(function (error) { show('source-encoding-result', error.message); });
      });
    });
    reloadProtected.push(loadSourceEncodings);
    reloadProtected.push(loadRuntimeSettings);

    wizardForm.addEventListener("submit", function (event) {
      event.preventDefault();
      var model = document.getElementById("embedding-model-select").value;
      var device = document.getElementById("embedding-device-select");
      var payload = {
        embedding_model_alias: model,
        device: device.disabled
          ? (savedRuntimeSettings && savedRuntimeSettings.embedding_model_alias === model ? savedRuntimeSettings.device : "auto")
          : device.value,
        document_processing_enabled: Boolean(document.getElementById("docling-enabled-checkbox").checked)
      };
      indexAction(function () {
        return call("POST", API + "/wizard", payload).then(function (job) {
          return job.job_id ? waitForJob(job.job_id, Date.now() + 30 * 60 * 1000) :
            waitForIndex(Date.now() + 30 * 60 * 1000);
        });
      });
    });
    document.getElementById("admin-reindex-button").addEventListener("click", function () {
      knowledgeAction('reindex');
    });
  }
});
