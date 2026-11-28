"use strict";
const get = (id) => document.getElementById(id);
const titles = ["等待采购确认", "开始生成", "草稿中途改期", "更正已发答复", "重开后兑现"];
let current = 0;
let record;
let steps;

function decode(v) {
  const required = ["unconfirmed_does_not_wake", "inflight_rebased", "correction_links_original",
    "both_desks_received", "addressed_outputs_only", "reopen_delivers_pending_promise"];
  const checks = ["sales_after_inflight_update", "sales_correction", "after_restart"];
  if (!required.every(k => v.checks?.[k] === true) || !checks.every(k => v.office_answer_checks?.[k] === true)) {
    throw new Error("请选择 demo.py 生成且流程与答复检查均通过的 verdict.json。");
  }
  const [first, correction] = v.sales_messages ?? [];
  const [reopen] = v.after_reopen ?? [];
  const [old, fresh] = v.inflight_attempts ?? [];
  if (!first || !correction || !reopen || old?.state !== "obsolete" || fresh?.state !== "published" ||
      correction.replaces !== first.id || ![first, correction, reopen].every(m =>
        m.owner === "sales" && typeof m.text === "string" && Number.isSafeInteger(m.id) &&
        Array.isArray(m.evidence) && m.evidence.every(Number.isSafeInteger))) {
    throw new Error("文件中缺少这张合成订单的答复、更正或工作依据。");
  }
  return {first, correction, reopen};
}

function receipt(message) {
  return "信件 #" + message.id + " · 依据 " + message.evidence.map(n => "#" + n).join("、");
}
function timeline(r) {
  return [
    ["O7", "销售留下待办", "等采购本人确认后，告诉销售交期与数量。", "数量 18 件。采购的暂估尚未确认。",
      "任务保存在中央工作库，等待约定来源。", "等待确认", "此时没有对销售投递信件。"],
    ["O7", "确认唤醒了模型", "采购确认 12 月 4 日交货。工作线程读取这一版事实，开始生成。",
      "采购确认 2026-12-04，销售报告 18 件。", "夹具在第一段模型文本返回中央接收器时停住，准备提交改期。",
      "仍在等待", "首段只进入草稿。"],
    ["O7", "改期只让相关草稿重算", "采购在生成途中把日期改为 12 月 7 日。销售最终只收到依据新日期的答复。",
      "采购确认 2026-12-07，数量仍为 18 件。", "旧尝试记作 obsolete，新尝试记作 published。",
      r.first.text, receipt(r.first)],
    ["O7", "已发答复有了更正", "采购再改交期时，销售已经收到了第一封信。中央保留原信，并补发一封更正。",
      "采购最终确认 2026-12-11，数量 18 件。", "更正引用先前的信件 #" + r.correction.replaces + "。",
      r.correction.text, receipt(r.correction)],
    ["O8", "服务重开后继续兑现", "第二张订单在重开前只知道数量。重开后，采购补上确认，等待中的任务随即恢复。",
      "采购确认 2026-12-15，销售报告 25 件。", "从持久工作库恢复等待条件，向原收件人交付。",
      r.reopen.text, receipt(r.reopen)]
  ];
}
function render() {
  const [order, title, text, fact, decision, mail, ref] = steps[current];
  const fields = {order:"工单 " + order, counter:(current+1) + " / " + steps.length,
    "step-title":title,"detail-text":text, fact, decision, mail, receipt:ref};
  Object.entries(fields).forEach(([key,value]) => { get(key).textContent = value; });
  Array.from(get("steps").querySelectorAll("button")).forEach((btn,i) => {
    if (i === current) btn.setAttribute("aria-current", "step");
    else btn.removeAttribute("aria-current");
  });
  get("previous").disabled = current === 0;
  get("next").disabled = current === steps.length-1;
}
function select(index) {
  current = Math.max(0, Math.min(index, steps.length-1));
  render();
}
titles.forEach((title, i) => {
  const li = document.createElement("li");
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = title;
  button.addEventListener("click", () => select(i));
  li.append(button);
  get("steps").append(li);
});
function load(v, name) {
  record = decode(v);
  steps = timeline(record);
  get("source").textContent = name;
  select(0);
}
get("previous").addEventListener("click", () => select(current-1));
get("next").addEventListener("click", () => select(current+1));
document.addEventListener("keydown", event => {
  if (event.target.tagName === "INPUT" || event.altKey || event.ctrlKey || event.metaKey) return;
  if (["ArrowLeft","ArrowRight"].includes(event.key)) {
    event.preventDefault();
    select(current + (event.key === "ArrowLeft" ? -1 : 1));
  }
});
let lastFile = 0;
get("file").addEventListener("change", async event => {
  const ticket = ++lastFile;
  const file = event.target.files[0];
  if (!file) return;
  try {
    if (file.size > 512*1024) throw new Error("请选择小于 512 KiB 的演示回执。");
    const v = JSON.parse(await file.text());
    if (ticket !== lastFile) return;
    load(v, "本机演示 · " + file.name);
    get("file-status").textContent = "已载入本次结果。";
  } catch (e) {
    if (ticket === lastFile) get("file-status").textContent = e.message;
  }
});
load(officeSample, "Qwen3-8B-NVFP4 · 合成工单实测摘录");
