(function () {
  "use strict";

  const form = document.getElementById("ask-form");
  const input = document.getElementById("question-input");
  const charCount = document.getElementById("char-count");
  const askButton = document.getElementById("ask-button");
  const examplesList = document.getElementById("examples-list");
  const statusBanner = document.getElementById("status-banner");
  const sqlSection = document.getElementById("sql-section");
  const sqlOutput = document.getElementById("sql-output");
  const copySqlBtn = document.getElementById("copy-sql-btn");
  const resultsSection = document.getElementById("results-section");
  const resultsHead = document.getElementById("results-head");
  const resultsBody = document.getElementById("results-body");
  const rowCount = document.getElementById("row-count");

  function updateCharCount() {
    charCount.textContent = input.value.length + " / 500";
  }

  function showBanner(type, message) {
    statusBanner.className = "banner " + type;
    statusBanner.textContent = message;
  }

  function clearOutputs() {
    statusBanner.className = "banner hidden";
    statusBanner.textContent = "";
    sqlSection.classList.add("hidden");
    sqlOutput.textContent = "";
    resultsSection.classList.add("hidden");
    resultsHead.textContent = "";
    resultsBody.textContent = "";
    rowCount.textContent = "";
  }

  function renderSql(sql) {
    if (!sql) {
      sqlSection.classList.add("hidden");
      return;
    }
    sqlOutput.textContent = sql;
    sqlSection.classList.remove("hidden");
  }

  function renderTable(columns, rows) {
    if (!columns || columns.length === 0) {
      resultsSection.classList.add("hidden");
      return;
    }

    const headRow = document.createElement("tr");
    columns.forEach(function (col) {
      const th = document.createElement("th");
      th.textContent = col;
      headRow.appendChild(th);
    });
    resultsHead.appendChild(headRow);

    if (rows.length === 0) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = columns.length;
      td.textContent = "No rows matched this query.";
      td.className = "muted";
      tr.appendChild(td);
      resultsBody.appendChild(tr);
    } else {
      rows.forEach(function (row) {
        const tr = document.createElement("tr");
        row.forEach(function (cell) {
          const td = document.createElement("td");
          td.textContent = cell === null || cell === undefined ? "NULL" : String(cell);
          tr.appendChild(td);
        });
        resultsBody.appendChild(tr);
      });
    }

    rowCount.textContent = rows.length + (rows.length === 1 ? " row" : " rows");
    resultsSection.classList.remove("hidden");
  }

  async function loadExamples() {
    try {
      const res = await fetch("/examples");
      if (!res.ok) return;
      const data = await res.json();
      examplesList.textContent = "";
      (data.examples || []).forEach(function (question) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "example-chip";
        btn.textContent = question;
        btn.addEventListener("click", function () {
          input.value = question;
          updateCharCount();
          input.focus();
        });
        examplesList.appendChild(btn);
      });
    } catch (_err) {
      // Silently ignore if examples fail to load
    }
  }

  async function submitQuestion(event) {
    event.preventDefault();
    const question = input.value.trim();

    clearOutputs();

    if (question.length < 1 || question.length > 500) {
      showBanner("warn", "Please enter a question between 1 and 500 characters.");
      return;
    }

    askButton.disabled = true;
    askButton.textContent = "Running...";

    try {
      const res = await fetch("/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: question }),
      });

      const data = await res.json();

      renderSql(data.sql);

      if (data.status === "ok") {
        showBanner("ok", data.message || "Query succeeded.");
        renderTable(data.columns, data.rows);
      } else if (data.status === "unanswerable") {
        showBanner("warn", data.message || "This question cannot be answered from the available data.");
      } else if (data.status === "blocked") {
        showBanner("error", data.message || "This query was blocked for safety reasons.");
      } else if (data.status === "rate_limited") {
        showBanner("warn", data.message || "Too many requests. Please wait a minute and try again.");
      } else {
        showBanner("error", data.message || "Something went wrong while running your question.");
      }
    } catch (_err) {
      showBanner("error", "Could not reach the AskDB server. Please try again.");
    } finally {
      askButton.disabled = false;
      askButton.textContent = "Ask";
    }
  }

  copySqlBtn.addEventListener("click", async function () {
    const sql = sqlOutput.textContent;
    if (!sql) return;
    try {
      await navigator.clipboard.writeText(sql);
      copySqlBtn.textContent = "Copied!";
      setTimeout(function () {
        copySqlBtn.textContent = "Copy SQL";
      }, 1500);
    } catch (_err) {
      copySqlBtn.textContent = "Copy failed";
    }
  });

  input.addEventListener("input", updateCharCount);
  input.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      form.requestSubmit();
    }
  });
  form.addEventListener("submit", submitQuestion);

  updateCharCount();
  loadExamples();
})();
