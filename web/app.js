"use strict";

const form = document.getElementById("controls");
const scenario = document.getElementById("scenario");
const customer = document.getElementById("customer");
const mode = document.getElementById("mode");
const status = document.getElementById("status");
const results = document.getElementById("results");
const cards = document.getElementById("cards");
const percentage = new Intl.NumberFormat("ru-RU", { style: "percent", maximumFractionDigits: 2 });
const integer = new Intl.NumberFormat("ru-RU");
const dateFormat = new Intl.DateTimeFormat("ru-RU");
const modelNames = {
  reference_popular: "Популярные товары",
  reference_copurchase: "Совместные покупки",
  popular: "Популярное в сегменте",
  history: "Граф покупок",
  hybrid: "Граф и каталог",
};
const cohortNames = {
  A: "Основная группа",
  B: "Холодный старт",
  all: "Все клиенты",
  one_order: "Один заказ",
  rare_anchor: "Редкий товар",
  covered_by_history: "С выдачей по истории",
};
let currentRequest;

function node(tag, value, className) {
  const element = document.createElement(tag);
  element.textContent = value;
  if (className) element.className = className;
  return element;
}

async function getJSON(path, signal) {
  const response = await fetch(path, { signal });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || "Запрос не выполнен.");
  return payload;
}

function renderBacktest(report) {
  const cohort = document.getElementById("backtest-cohort");
  const models = document.getElementById("backtest-models");
  const start = dateFormat.format(new Date(`${report.cutoff}T00:00:00`));
  const end = dateFormat.format(new Date(`${report.check_through}T00:00:00`));
  document.getElementById("backtest-period").textContent = `Период проверки ${start}–${end}`;

  for (const key of Object.keys(report.cohorts)) {
    const label = key.split("/").map(part => cohortNames[part] || part).join(" · ");
    cohort.add(new Option(label, key));
  }
  const renderCohort = () => {
    const entries = Object.entries(report.cohorts[cohort.value]);
    document.getElementById("backtest-count").textContent = `Клиентов в группе: ${integer.format(entries[0][1].customers)}`;
    models.replaceChildren(...entries.map(([key, stats]) => {
      const row = node("tr", "");
      const label = node("th", modelNames[key] || key);
      label.scope = "row";
      row.append(label, ...[stats.precision_at_3, stats.fill_rate_at_least_one, stats.fill_rate_all_three]
        .map(value => node("td", percentage.format(value))));
      return row;
    }));
  };
  cohort.addEventListener("change", renderCohort);
  renderCohort();
}

function renderCatalog(report) {
  const snapshot = report.snapshot.split(" ")[0];
  document.getElementById("catalog-date").textContent = `Снимок каталога от ${dateFormat.format(new Date(`${snapshot}T00:00:00`))}`;
  const labels = {
    offers: "Позиций в каталоге",
    available_offers: "Позиций в наличии",
    matched: "Сопоставлено с продажами",
    matched_available: "В наличии среди сопоставленных",
    ambiguous: "Неоднозначные совпадения",
    unmatched: "Товары без совпадений",
  };
  document.getElementById("catalog-metrics").replaceChildren(...Object.entries(labels).map(([key, label]) => {
    const metric = node("div", "");
    metric.append(node("dt", label), node("dd", integer.format(report.summary[key] ?? 0)));
    return metric;
  }));
}

async function loadReport(name, renderReport) {
  const message = document.getElementById(`${name}-status`);
  try {
    renderReport(await getJSON(`/api/${name}`));
    message.textContent = "";
    document.getElementById(`${name}-content`).hidden = false;
    document.getElementById(`${name}-json`).hidden = false;
  } catch (error) {
    message.textContent = error.message;
  }
}

function renderReason(reason, anchors, product) {
  const block = node("div", "", "reason");
  const path = node("div", "", "path");
  const arrow = () => {
    const element = node("span", "→", "arrow");
    element.setAttribute("aria-hidden", "true");
    return element;
  };
  if (reason.source) path.append(node("span", anchors.get(reason.source), "path-product"), arrow());
  path.append(node("span", reason.label, "link-kind"), arrow(), node("span", product, "path-product"));
  block.append(path, node("p", reason.evidence));
  if (reason.url) {
    const source = node("a", "Открыть источник");
    source.href = reason.url;
    source.target = "_blank";
    source.rel = "noopener noreferrer";
    block.append(source);
  }
  return block;
}

function render(payload) {
  const anchors = new Map(payload.anchors.map(item => [item.id, item.name]));
  const cold = payload.order_count === 1 ? " · Первый заказ" : "";
  document.getElementById("context-meta").textContent = `${payload.segment}${cold} · Срез на ${payload.as_of}`;
  document.getElementById("anchors").replaceChildren(...Array.from(anchors.values(), name => node("li", name)));
  const output = payload.recommendations.map((item, index) => {
    const card = node("article", "", "card");
    const details = node("details", "");
    details.open = index === 0;
    details.append(node("summary", "Почему предложено"));
    for (const reason of item.reasons) details.append(renderReason(reason, anchors, item.name));
    card.append(node("h3", item.name), details);
    return card;
  });
  if (!output.length) output.push(node("p", "Для этого заказа в выбранном источнике нет подходящих предложений.", "card empty"));
  cards.replaceChildren(...output);
  results.hidden = false;
}

async function loadRecommendations() {
  const id = scenario.value || customer.value.trim();
  currentRequest?.abort();
  if (!id) {
    results.hidden = true;
    status.textContent = "";
    return;
  }
  const request = new AbortController();
  currentRequest = request;
  status.textContent = "Собираем рекомендации…";
  results.hidden = true;
  const query = new URLSearchParams({ customer: id, mode: mode.value });
  try {
    const payload = await getJSON(`/api/recommendations?${query}`, request.signal);
    status.textContent = "";
    render(payload);
  } catch (error) {
    if (error.name !== "AbortError") status.textContent = error.message;
  }
}

form.addEventListener("submit", event => {
  event.preventDefault();
  loadRecommendations();
});
function updateCustomerField() {
  document.getElementById("customer-field").hidden = Boolean(scenario.value);
  customer.required = !scenario.value;
}

scenario.addEventListener("change", () => {
  updateCustomerField();
  if (!scenario.value) customer.focus();
  loadRecommendations();
});
mode.addEventListener("change", loadRecommendations);

async function initialize() {
  try {
    const config = await getJSON("/api/config");
    const notice = document.getElementById("data-mode");
    notice.textContent = config.demo ? "Демонстрационные данные" : "Обезличенная история продаж";
    notice.hidden = false;
    if (config.has_catalog_links === false) {
      const hybrid = mode.querySelector('[value="hybrid"]');
      hybrid.hidden = true;
      hybrid.disabled = true;
      mode.value = "history";
    }
    for (const item of config.scenarios) scenario.add(new Option(item.label, item.id));
    if (!config.demo && scenario.options.length) scenario.add(new Option("Ввести ID клиента", ""));
    document.getElementById("scenario-field").hidden = !scenario.options.length;
    updateCustomerField();
    document.getElementById("submit").disabled = false;
    status.textContent = "";
    if (scenario.value) await loadRecommendations();
  } catch (error) {
    status.textContent = error.message;
  }
}

initialize();
loadReport("backtest", renderBacktest);
loadReport("catalog", renderCatalog);
