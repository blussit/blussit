const pptxgen = require("pptxgenjs");
const React = require("react"), RDS = require("react-dom/server"), sharp = require("sharp");
const fi = require("react-icons/fi"), fa = require("react-icons/fa");
const { applyTheme } = require("/home/lap-46/.claude/skills/synced/14b360ce-c2ca-42e3-ae24-9a9281aa01a0_b314bb82-9aec-4a6b-b125-881fbb9c5b36/pptx/scripts/apply_theme.js");

const THEME = { name: "Blussit", headFontFace: "Arial", bodyFontFace: "Arial",
  colors: { dk1:"0B0B0B", lt1:"FFFFFF", dk2:"5F6368", lt2:"FFF8E1", accent1:"FCB501", accent2:"B98200", accent3:"F3E5B5", accent4:"DDDDDD", accent5:"F1E3AD", accent6:"EADFB8", hlink:"0B0B0B", folHlink:"5F6368" } };

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE";
pres.title = "Blussit Franchise Partnership";
pres.author = "Blussit";
pres.company = "Blussit";
pres.theme = { headFontFace: "Arial", bodyFontFace: "Arial" };
const C = pres.SchemeColor;
const k = 13.3333 / 1440;
const X = v => +(v * k).toFixed(4);
const A = "assets/";
const FONT = "Arial";

async function icon(Comp, hex = "#0B0B0B") {
  const svg = RDS.renderToStaticMarkup(React.createElement(Comp, { color: hex, size: 256 }));
  const buf = await sharp(Buffer.from(svg)).png().toBuffer();
  return "image/png;base64," + buf.toString("base64");
}

// ---------- layouts ----------
const titleBase = { type: "title", x: X(64), y: 1.2, w: X(1312), h: 0.8, fontFace: "Arial", fontSize: 38, bold: true, color: C.text1, valign: "top", align: "left", margin: 0 };
const footerObjs = [
  { image: { x: X(64), y: X(44), w: 2.13, h: 0.278, path: A + "logo.png", altText: "Blussit logo" } },
  { text: { text: "blussit.com", options: { x: X(64), y: 7.0, w: 1.2, h: 0.25, fontSize: 10, color: C.text2, margin: 0, fontFace: "Arial" } } },
];
const slideNum = { x: 1.9, y: 7.0, w: 0.5, h: 0.25, fontSize: 10, color: C.text2, fontFace: "Arial", margin: 0 };
pres.defineSlideMaster({ title: "COVER", background: { color: C.background1 }, objects: [] });
pres.defineSlideMaster({ title: "CONTENT", background: { color: C.background1 }, objects: [...footerObjs, { placeholder: { options: { ...titleBase, name: "title" }, text: "" } }], slideNumber: slideNum });
pres.defineSlideMaster({ title: "CONTENT_TALL", background: { color: C.background1 }, objects: [...footerObjs, { placeholder: { options: { ...titleBase, name: "title", w: 7.7, h: 1.3 }, text: "" } }], slideNumber: slideNum });

// ---------- helpers ----------
function T(s, text, o) {
  s.addText(text, { isTextBox: true, fontFace: FONT, margin: 0, color: C.text1, valign: "top", ...o, x: X(o.x), y: X(o.y), w: X(o.w), h: X(o.h) });
}
function R(s, o) {
  const { x, y, w, h, shape = "rect", fill, line, name, radius } = o;
  const opts = { x: X(x), y: X(y), w: X(w), h: X(h), objectName: name };
  opts.fill = fill ? { color: fill } : { type: "none" };
  opts.line = line ? { color: line, width: o.lw || 1.25 } : { type: "none" };
  if (shape === "round") { opts.rectRadius = X(radius || 22); s.addShape(pres.ShapeType.roundRect, opts); }
  else if (shape === "oval") s.addShape(pres.ShapeType.ellipse, opts);
  else s.addShape(pres.ShapeType.rect, opts);
}
const card = (s, x, y, w, h, o = {}) => R(s, { x, y, w, h, shape: "round", fill: o.fill || C.background1, line: o.line === undefined ? C.accent3 : o.line, radius: o.radius || 20, name: o.name || "Card" });
const dash = (s, x, y, w, color = C.accent6) => s.addShape(pres.ShapeType.line, { x: X(x), y: X(y), w: X(w), h: 0, line: { color, width: 0.75, dashType: "dash" } });
function eyebrow(s, text, y = 100) { T(s, text.toUpperCase(), { x: 64, y, w: 800, h: 24, fontSize: 11, bold: true, color: C.accent2, charSpacing: 3, objectName: "Eyebrow" }); }
function title(s, runs) { s.addText(runs, { placeholder: "title", align: "left" }); }
const Y = t => ({ text: t, options: { color: C.accent2 } });
const K = t => ({ text: t, options: { color: C.text1 } });
function chip(s, text, x, y, w, fill = C.accent1, color = C.text1) {
  R(s, { x, y, w, h: 30, shape: "round", fill, radius: 15, name: "Chip" });
  T(s, text, { x, y, w, h: 30, fontSize: 10, bold: true, align: "center", valign: "middle", color });
}
function sub(s, text, y) { T(s, text, { x: 64, y, w: 1312, h: 34, fontSize: 14, color: C.text2, objectName: "Subtitle" }); }
function note(s, text, y = 712, w = 1312) { T(s, text, { x: 64, y, w, h: 34, fontSize: 10, color: C.text2, objectName: "Footnote" }); }
function iconCircle(s, ic, x, y, d = 44, fill = C.background2) {
  R(s, { x, y, w: d, h: d, shape: "oval", fill, line: C.accent3, name: "Icon Circle" });
  const p = d * 0.5; s.addImage({ data: ic, x: X(x + (d - p) / 2), y: X(y + (d - p) / 2), w: X(p), h: X(p), altText: "icon" });
}
function bullets(s, items, o) {
  s.addText(items.map((t, i) => ({ text: t, options: { bullet: { indent: 14 }, breakLine: i < items.length - 1, paraSpaceAfter: o.gap || 6 } })),
    { isTextBox: true, fontFace: FONT, margin: 0, valign: "top", color: o.color || C.text1, fontSize: o.fontSize || 12, x: X(o.x), y: X(o.y), w: X(o.w), h: X(o.h) });
}

(async () => {
  const ic = {};
  const set = { cal: fi.FiCalendar, phone: fi.FiSmartphone, book: fi.FiBookOpen, trend: fi.FiTrendingUp, shield: fi.FiShield, head: fi.FiHeadphones, mega: fa.FaBullhorn, rep: fi.FiRepeat,
    clock: fi.FiClock, grid: fi.FiGrid, users: fi.FiUsers, chart: fi.FiBarChart2, card: fi.FiCreditCard, msg: fi.FiMessageCircle, id: fi.FiUserCheck, pin: fi.FiMapPin, x: fi.FiX, check: fi.FiCheck, brief: fi.FiBriefcase, layers: fi.FiLayers, award: fi.FiAward };
  for (const [n, c] of Object.entries(set)) ic[n] = await icon(c);
  const icW = await icon(fi.FiCheck, "#0B0B0B"), icGray = await icon(fi.FiX, "#5F6368");

  // ===== 1 COVER =====
  { const s = pres.addSlide({ masterName: "COVER" });
    s.addImage({ path: A + "cover.png", x: X(640), y: 0, w: X(800), h: 7.5, altText: "Blussit captain washing a black SUV at the customer's doorstep" });
    s.addImage({ path: A + "logo.png", x: X(80), y: X(64), w: X(307), h: X(40), altText: "Blussit logo" });
    T(s, "FRANCHISE PARTNERSHIP · PAN INDIA", { x: 80, y: 190, w: 600, h: 24, fontSize: 12, bold: true, color: C.accent2, charSpacing: 3 });
    T(s, "BLUSSIT", { x: 80, y: 220, w: 640, h: 150, fontSize: 80, bold: true, objectName: "Cover Title" });
    T(s, [{ text: "Franchise ", options: { color: C.text1 } }, { text: "Partner", options: { color: C.accent2 } }], { x: 80, y: 370, w: 640, h: 80, fontSize: 40, bold: true });
    T(s, "Premium Car Wash At Your Doorstep", { x: 80, y: 470, w: 640, h: 40, fontSize: 22, bold: true, objectName: "Tagline" });
    T(s, "A technology-led doorstep car care business model for entrepreneurs and investors across India.", { x: 80, y: 520, w: 560, h: 60, fontSize: 15, color: C.text2 });
    ["Registered LLP", "1000+ Platform Users", "Confirmed Bookings"].forEach((t, i) => { const w = [150, 190, 190][i], x = 80 + [0, 162, 364][i]; R(s, { x, y: 612, w, h: 34, shape: "round", fill: C.background1, line: C.accent3, radius: 17, name: "Credential Chip" }); T(s, t, { x, y: 612, w, h: 34, fontSize: 11, bold: true, align: "center", valign: "middle" }); });
    s.addImage({ path: A + "mark.png", x: X(80), y: X(684), w: X(40), h: X(39), altText: "Blussit B mark" });
    T(s, "www.blussit.com", { x: 136, y: 684, w: 400, h: 40, fontSize: 14, bold: true, valign: "middle" });
    s.addNotes("Cover. Blussit franchise partnership opportunity, open across India.");
  }

  // ===== 2 COMPANY OVERVIEW =====
  { const s = pres.addSlide({ masterName: "CONTENT_TALL" });
    s.addImage({ path: A + "about.png", x: X(820), y: 0, w: X(620), h: 7.5, altText: "Blussit detailing a black car in a studio" });
    eyebrow(s, "01 · Company Overview", 100);
    title(s, [K("Blussit At "), Y("A Glance")]);
    T(s, "Blussit is a government-registered LLP running a technology-led doorstep car and bike care business. Customers book on our platform, and trained captains serve them at home with a complete kit.", { x: 64, y: 235, w: 700, h: 110, fontSize: 14, color: C.text2 });
    const st = [["LLP", "Registered with the Government of India", "award"], ["1000+", "Users already on the Blussit platform", "users"], ["4 + Add-Ons", "Core services for cars and bikes", "layers"], ["Pan India", "Franchise partnerships open across cities", "pin"]];
    st.forEach(([b, l, i], n) => { const x = 64 + (n % 2) * 352, y = 365 + Math.floor(n / 2) * 128;
      card(s, x, y, 336, 114, { name: "Stat Card" });
      iconCircle(s, ic[i], x + 20, y + 18, 40);
      T(s, b, { x: x + 72, y: y + 14, w: 250, h: 46, fontSize: 22, bold: true, valign: "middle" });
      T(s, l, { x: x + 20, y: y + 68, w: 300, h: 36, fontSize: 11, color: C.text2 }); });
    R(s, { x: 64, y: 634, w: 688, h: 76, shape: "round", fill: C.text1, radius: 18, name: "Vision Banner" });
    T(s, [{ text: "Our vision: ", options: { bold: true, color: C.accent1 } }, { text: "build India's most trusted doorstep vehicle care network through local franchise partners.", options: { color: C.background1 } }], { x: 90, y: 634, w: 640, h: 76, fontSize: 13, valign: "middle" });
  }

  // ===== 3 MARKET =====
  { const s = pres.addSlide({ masterName: "CONTENT" });
    eyebrow(s, "02 · Market Opportunity", 100);
    title(s, [K("Why Doorstep Car Care, "), Y("Why Now")]);
    sub(s, "Vehicle care is a daily-life need, and the way it is delivered is still largely unorganised.", 205);
    const d = [["trend", "Growing Vehicle Base", "More cars and bikes join Indian roads every year, and every one of them needs regular cleaning."], ["clock", "Time-Poor Customers", "Customers prefer a trusted service at their home or society over a trip to a garage."], ["grid", "Fragmented Sector", "Car washing is mostly local and informal, with little standard quality, pricing or digital booking."], ["rep", "Repeat Demand", "Vehicles are cleaned weekly or monthly, so one customer becomes steady recurring revenue."]];
    d.forEach(([i, b, t], n) => { const x = 64 + n * 333, w = 313;
      card(s, x, 270, w, 286, { name: "Driver Card" });
      iconCircle(s, ic[i], x + 24, 294, 52);
      T(s, b, { x: x + 24, y: 366, w: w - 48, h: 56, fontSize: 16, bold: true });
      T(s, t, { x: x + 24, y: 432, w: w - 48, h: 116, fontSize: 13, color: C.text2 }); });
    R(s, { x: 64, y: 584, w: 1312, h: 110, shape: "round", fill: C.text1, radius: 20, name: "Opportunity Banner" });
    T(s, "The Opportunity", { x: 96, y: 604, w: 300, h: 26, fontSize: 12, bold: true, color: C.accent1, charSpacing: 2 });
    T(s, "Blussit brings an organised, branded and technology-led layer to this daily need, and franchise partners own the local business on top of it.", { x: 96, y: 634, w: 1230, h: 50, fontSize: 15, bold: true, color: C.background1 });
  }

  // ===== 4 BUSINESS MODEL =====
  { const s = pres.addSlide({ masterName: "CONTENT" });
    eyebrow(s, "03 · Business Model", 100);
    title(s, [K("How The "), Y("Partnership Works")]);
    sub(s, "Blussit generates the demand and runs the system. The partner owns the kit and earns a share of every booking.", 205);
    const fl = [["1", "Customer Books", "Through the Blussit app, website or WhatsApp."], ["2", "Job Is Assigned", "The platform assigns it to your kit and captain."], ["3", "Captain Serves", "A trained captain completes the service at the doorstep."], ["4", "Payment Is Tracked", "Every payment is recorded digitally on the platform."], ["5", "Revenue Is Shared", "70% to the partner and 30% to Blussit."]];
    fl.forEach(([n, b, d], i) => { const x = 64 + i * 268.5, w = 243, last = i === 4;
      card(s, x, 262, w, 168, { fill: last ? C.accent1 : C.background1, line: last ? null : C.accent3, name: "Flow Step" });
      R(s, { x: x + 18, y: 278, w: 34, h: 34, shape: "oval", fill: last ? C.text1 : C.accent1, name: "Step Number" });
      T(s, n, { x: x + 18, y: 278, w: 34, h: 34, fontSize: 13, bold: true, align: "center", valign: "middle", color: last ? C.accent1 : C.text1 });
      T(s, b, { x: x + 18, y: 324, w: w - 30, h: 26, fontSize: 14, bold: true });
      T(s, d, { x: x + 18, y: 354, w: w - 32, h: 66, fontSize: 11, color: last ? C.text1 : C.text2 });
      if (i < 4) T(s, "›", { x: x + w, y: 262, w: 25.5, h: 168, fontSize: 24, bold: true, color: C.accent2, align: "center", valign: "middle" }); });
    card(s, 64, 455, 646, 246, { name: "Blussit Provides" });
    chip(s, "BLUSSIT PROVIDES", 88, 473, 190, C.text1, C.accent1);
    bullets(s, ["Confirmed bookings through our platform", "Booking app, captain app and manager dashboard", "Brand, marketing and customer support", "Captain training and quality standards", "Payment tracking and complete management"], { x: 88, y: 520, w: 598, h: 170, fontSize: 13, gap: 8 });
    card(s, 730, 455, 646, 246, { name: "Partner Provides" });
    chip(s, "PARTNER PROVIDES", 754, 473, 190, C.accent1);
    bullets(s, ["One-time investment of ₹2,00,000 per kit", "One captain hired for the kit, at ₹15,000 a month", "Chemicals and other costs, about ₹1,000 a month"], { x: 754, y: 520, w: 598, h: 90, fontSize: 13, gap: 8 });
    R(s, { x: 754, y: 622, w: 598, h: 60, shape: "round", fill: C.background2, line: C.accent3, radius: 14, name: "Partner Earns" });
    T(s, [{ text: "In return: ", options: { bold: true, color: C.accent2 } }, { text: "the partner keeps 70% of every booking on the kit.", options: { bold: true } }], { x: 774, y: 622, w: 560, h: 60, fontSize: 13, valign: "middle" });
  }

  // ===== 5 REVENUE ENGINE =====
  { const s = pres.addSlide({ masterName: "CONTENT" });
    eyebrow(s, "04 · Revenue Engine", 100);
    title(s, [K("What Each Kit "), Y("Earns From")]);
    sub(s, "A balanced mix of everyday washes and premium services. Indore price ranges; other cities vary with the local market.", 205);
    R(s, { x: 64, y: 262, w: 860, h: 44, shape: "round", fill: C.text1, radius: 12, name: "Table Header" });
    [["SERVICE", 90, 300], ["WHAT IT COVERS", 380, 330], ["INDORE PRICE", 700, 200]].forEach(([t, x, w], i) => T(s, t, { x, y: 262, w, h: 44, fontSize: 10, bold: true, color: C.accent1, valign: "middle", charSpacing: 2, align: i === 2 ? "right" : "left" }));
    const rows = [["Jet Wash", "Quick pressure wash, fresh and clean", "₹250–300"], ["Star Wash", "Foam wash with detailed exterior finish", "₹350–450"], ["Waterless Wash", "Eco-friendly, saves water", "₹350–450"], ["Deep Cleaning", "Interior vacuum, seats and dashboard", "₹700–1,000"], ["Rubbing & Polishing", "Premium add-on for higher booking value", "₹1,499–1,999"]];
    rows.forEach(([a, b, c], i) => { const y = 316 + i * 74, last = i === 4;
      card(s, 64, y, 860, 64, { radius: 12, fill: last ? C.background2 : C.background1, name: "Service Row" });
      T(s, a, { x: 90, y, w: 280, h: 64, fontSize: 15, bold: true, valign: "middle" });
      T(s, b, { x: 380, y, w: 330, h: 64, fontSize: 12, color: C.text2, valign: "middle" });
      T(s, c, { x: 700, y, w: 200, h: 64, fontSize: 17, bold: true, valign: "middle", align: "right", color: last ? C.accent2 : C.text1 }); });
    R(s, { x: 960, y: 262, w: 416, h: 160, shape: "round", fill: C.accent1, radius: 20, name: "Average Ticket" });
    T(s, "AVERAGE BOOKING VALUE", { x: 990, y: 282, w: 360, h: 22, fontSize: 10, bold: true, charSpacing: 2 });
    T(s, "₹800", { x: 990, y: 308, w: 360, h: 70, fontSize: 52, bold: true, valign: "middle" });
    T(s, "Across all services, including polishing jobs", { x: 990, y: 382, w: 360, h: 30, fontSize: 12 });
    card(s, 960, 442, 416, 244, { name: "Repeat Revenue" });
    iconCircle(s, ic.rep, 986, 462, 44);
    T(s, "Recurring Revenue", { x: 1042, y: 462, w: 310, h: 44, fontSize: 16, bold: true, valign: "middle" });
    bullets(s, ["Subscription plans for regular customers", "Society and community packages", "Bike and car services on one platform", "Add-ons that lift every booking"], { x: 986, y: 524, w: 366, h: 150, fontSize: 12, gap: 8 });
  }

  // ===== 6 FRANCHISE PACKAGE =====
  { const s = pres.addSlide({ masterName: "CONTENT_TALL" });
    s.addImage({ path: A + "offer.png", x: X(800), y: 0, w: X(640), h: 7.5, altText: "Blussit captain with the complete franchise kit" });
    eyebrow(s, "05 · The Franchise Package", 100);
    title(s, [K("One Kit. One Captain.\n"), Y("One Business.")]);
    T(s, "₹2,00,000", { x: 64, y: 280, w: 640, h: 96, fontSize: 60, bold: true, valign: "middle" });
    T(s, "one-time investment per kit", { x: 64, y: 376, w: 640, h: 28, fontSize: 14, color: C.text2 });
    const kit = [["Jet Pressure Machine", "Professional-grade washer"], ["Vacuum Cleaner", "For deep interior cleaning"], ["Polisher & Cloths", "Rubbing, polishing and finishing"], ["Starter Chemicals", "One-time stock that washes about 100 cars"], ["Complete Staff Training", "We train the captain you hire"], ["Platform Access", "Booking, captain app and dashboard"]];
    kit.forEach(([b, d], i) => { const x = 64 + (i % 2) * 330, y = 430 + Math.floor(i / 2) * 92;
      card(s, x, y, 316, 82, { radius: 16, name: "Kit Item" });
      R(s, { x: x + 14, y: y + 24, w: 34, h: 34, shape: "oval", fill: C.accent1, name: "Number" });
      T(s, String(i + 1), { x: x + 14, y: y + 24, w: 34, h: 34, fontSize: 12, bold: true, align: "center", valign: "middle" });
      T(s, b, { x: x + 60, y: y + 10, w: 244, h: 24, fontSize: 12, bold: true });
      T(s, d, { x: x + 60, y: y + 34, w: 244, h: 42, fontSize: 10, color: C.text2 }); });
    R(s, { x: 900, y: 506, w: 492, h: 206, shape: "round", fill: C.text1, radius: 20, name: "Deal Terms" });
    T(s, "DEAL TERMS", { x: 930, y: 522, w: 300, h: 22, fontSize: 10, bold: true, color: C.accent1, charSpacing: 2 });
    [["Revenue Share", "70% Partner · 30% Blussit"], ["Team", "1 captain per kit"], ["Running Cost", "About ₹1,000 a month"]].forEach(([a, b], i) => { const y = 552 + i * 50;
      if (i > 0) dash(s, 930, y - 3, 432, "5F6368");
      T(s, a, { x: 930, y, w: 180, h: 44, fontSize: 12, color: C.accent4, valign: "middle" });
      T(s, b, { x: 1100, y, w: 262, h: 44, fontSize: 14, bold: true, color: C.background1, align: "right", valign: "middle" }); });
  }

  // ===== 7 ROI =====
  { const s = pres.addSlide({ masterName: "CONTENT" });
    eyebrow(s, "06 · Return On Investment", 100);
    title(s, [K("Investment Back "), Y("In 6 Months")]);
    sub(s, "Cumulative balance in hand at 90 washes a month, against the ₹2,00,000 investment.", 205);
    card(s, 64, 258, 866, 372, { name: "Chart Card" });
    const cats = ["Month 1", "Month 2", "Month 3", "Month 4", "Month 5", "Month 6"];
    const vals = [34400, 68800, 103200, 137600, 172000, 206400];
    s.addChart([
      { type: pres.charts.BAR, data: [{ name: "Cumulative balance in hand", labels: cats, values: vals }], options: { chartColors: ["F1E3AD", "F1E3AD", "F1E3AD", "F1E3AD", "F1E3AD", "FCB501"], barGapWidthPct: 45, showValue: true, dataLabelPosition: "ctr", dataLabelFormatCode: '"₹"0.0,"K"', dataLabelFontSize: 11, dataLabelFontBold: true, dataLabelColor: "0B0B0B", dataLabelFontFace: "Arial" } },
      { type: pres.charts.LINE, data: [{ name: "Investment ₹2,00,000", labels: cats, values: cats.map(() => 200000) }], options: { chartColors: ["0B0B0B"], lineSize: 2, lineDash: ["dash"], lineDataSymbol: "none" } },
    ], { x: X(84), y: X(272), w: X(826), h: X(348), showLegend: true, legendPos: "b", legendFontSize: 11, legendFontFace: "Arial", legendColor: "5F6368",
      catAxisLabelColor: "5F6368", catAxisLabelFontSize: 11, catAxisLabelFontFace: "Arial", valAxisLabelColor: "5F6368", valAxisLabelFontSize: 11, valAxisLabelFontFace: "Arial", valAxisLabelFormatCode: '"₹"0,"K"', valAxisMaxVal: 250000, valAxisMinVal: 0, valAxisMajorUnit: 50000,
      valGridLine: { color: "EEEEEE", size: 0.75 }, catGridLine: { style: "none" }, valAxisLineShow: false });
    const side = [["~6 months", "payback at the minimum of 90 washes a month.", "k"], ["~5 months", "payback at 100 washes a month.", "w"], ["₹34,400–40,000", "monthly balance in hand after the captain's salary and running costs.", "w"]];
    side.forEach(([b, d, t], i) => { const y = 258 + i * 126, dark = t === "k";
      card(s, 970, y, 406, 114, { fill: dark ? C.text1 : C.background1, line: dark ? null : C.accent3, name: "ROI Card" });
      T(s, b, { x: 996, y: y + 12, w: 356, h: 40, fontSize: i === 2 ? 22 : 24, bold: true, valign: "middle", color: dark ? C.accent1 : C.text1 });
      T(s, d, { x: 996, y: y + 56, w: 356, h: 50, fontSize: 12, color: dark ? C.accent4 : C.text2 }); });
    card(s, 64, 646, 1312, 52, { fill: C.background2, line: C.accent3, radius: 14, name: "Assumptions" });
    T(s, [{ text: "Assumptions: ", options: { bold: true, color: C.accent2 } }, { text: "90 washes × ₹800 average booking, 70% partner share, less ₹15,000 captain salary and ₹1,000 running cost = ₹34,400 a month.", options: {} }], { x: 90, y: 646, w: 1260, h: 52, fontSize: 12, valign: "middle" });
    note(s, "Projection only, based on current Indore pricing and booking volumes. Actual results depend on bookings handled, service mix and operations. Not a guaranteed return.", 710);
  }

  // ===== 8 SCALE =====
  { const s = pres.addSlide({ masterName: "CONTENT" });
    eyebrow(s, "07 · Scale", 100);
    title(s, [K("Add One More Kit. "), Y("Double Your Earnings")]);
    sub(s, "For just ₹50,000 more, a second kit brings 80–90 additional bookings every month.", 205);
    card(s, 64, 262, 560, 352, { name: "One Kit Card" });
    chip(s, "WITH 1 KIT", 92, 284, 110, C.accent5);
    T(s, "90–100", { x: 92, y: 330, w: 500, h: 84, fontSize: 54, bold: true, valign: "middle" });
    T(s, "bookings every month", { x: 92, y: 414, w: 500, h: 28, fontSize: 14, color: C.text2 });
    [["Monthly balance in hand", "₹34,400 – ₹40,000"], ["Investment", "₹2,00,000"]].forEach(([a, b], j) => { const y = 470 + j * 56; dash(s, 92, y - 4, 504);
      T(s, a, { x: 92, y, w: 260, h: 44, fontSize: 13, valign: "middle" });
      T(s, b, { x: 340, y, w: 256, h: 44, fontSize: 16, bold: true, align: "right", valign: "middle" }); });
    R(s, { x: 640, y: 392, w: 96, h: 96, shape: "oval", fill: C.accent1, name: "Plus Bubble" });
    T(s, "+₹50K", { x: 640, y: 392, w: 96, h: 96, fontSize: 18, bold: true, align: "center", valign: "middle" });
    R(s, { x: 752, y: 262, w: 624, h: 352, shape: "round", fill: C.text1, radius: 20, name: "Two Kits Card" });
    chip(s, "WITH 2 KITS", 780, 284, 120, C.accent1);
    T(s, "180+", { x: 780, y: 330, w: 560, h: 84, fontSize: 54, bold: true, valign: "middle", color: C.accent1 });
    T(s, "bookings every month", { x: 780, y: 414, w: 560, h: 28, fontSize: 14, color: C.accent4 });
    [["Balance in hand (at 180 bookings)", "₹68,800"], ["Extra investment for the second kit", "Only ₹50,000"]].forEach(([a, b], j) => { const y = 470 + j * 56; dash(s, 780, y - 4, 568, "5F6368");
      T(s, a, { x: 780, y, w: 320, h: 44, fontSize: 13, valign: "middle", color: C.background1 });
      T(s, b, { x: 1100, y, w: 248, h: 44, fontSize: 16, bold: true, align: "right", valign: "middle", color: C.accent1 }); });
    R(s, { x: 64, y: 634, w: 1312, h: 64, shape: "round", fill: C.accent1, radius: 16, name: "Second Kit Banner" });
    T(s, "Second kit: pay ₹50,000 once, earn ₹28,800 to ₹34,400 extra every month, and recover it in about 2 months.", { x: 90, y: 634, w: 1260, h: 64, fontSize: 15, bold: true, valign: "middle", align: "center" });
    note(s, "Each kit needs one captain. Figures include ₹15,000 captain salary and ₹1,000 running cost per kit. Projections only, not guaranteed returns.");
  }

  // ===== 9 TECHNOLOGY =====
  { const s = pres.addSlide({ masterName: "CONTENT" });
    eyebrow(s, "08 · Technology & Operations", 100);
    title(s, [K("The Blussit "), Y("Operating System")]);
    sub(s, "One platform connects the customer, the captain and the partner, so nothing depends on guesswork.", 205);
    const col = [["phone", "Customer Side", "Demand and payments", ["Online booking through app and website", "WhatsApp confirmations and updates", "Secure online payments and payment links", "Subscription and society plans"]],
      ["id", "Captain Side", "Execution and quality", ["KYC-verified captains", "Step-by-step job flow in the captain app", "Location-stamped job steps", "Live job status for every booking"]],
      ["chart", "Partner Side", "Control and visibility", ["Dashboard for bookings and payments", "Quality checks and complaint handling", "Performance reports and KPIs", "Automatic alerts and reminders"]]];
    col.forEach(([i, b, sb, items], n) => { const x = 64 + n * 446, w = 420;
      card(s, x, 262, w, 340, { name: "Tech Column" });
      iconCircle(s, ic[i], x + 24, 282, 52);
      T(s, b, { x: x + 90, y: 282, w: w - 110, h: 28, fontSize: 18, bold: true, valign: "middle" });
      T(s, sb, { x: x + 90, y: 312, w: w - 110, h: 22, fontSize: 11, color: C.accent2, bold: true });
      dash(s, x + 24, 354, w - 48);
      bullets(s, items, { x: x + 24, y: 372, w: w - 48, h: 220, fontSize: 13, gap: 12 }); });
    R(s, { x: 64, y: 626, w: 1312, h: 76, shape: "round", fill: C.text1, radius: 20, name: "Platform Banner" });
    T(s, [{ text: "Every booking, payment and job step is digital and recorded. ", options: { bold: true, color: C.accent1 } }, { text: "Partners always know what is happening on their kit.", options: { color: C.background1 } }], { x: 94, y: 626, w: 1252, h: 76, fontSize: 15, valign: "middle" });
  }

  // ===== 10 SUPPORT =====
  { const s = pres.addSlide({ masterName: "CONTENT_TALL" });
    s.addImage({ path: A + "sup.png", x: X(880), y: 0, w: X(560), h: X(230), altText: "Blussit captain detailing a black car" });
    eyebrow(s, "09 · Partner Support", 100);
    title(s, [K("We Bring The Customers.\n"), Y("You Run The Kit.")]);
    const sg = [["cal", "Confirmed Bookings", "Customers book on our platform and jobs are assigned to your kit. No cold calling."], ["phone", "Digital Platform", "Booking app, captain app and a manager dashboard to track every job and payment."], ["book", "Staff Training", "Hands-on training for your captain on every service, tool and customer interaction."], ["trend", "High Earning", "Premium add-ons like polishing lift your average booking to around ₹800."], ["shield", "Complete Management", "Scheduling, quality checks, customer support and billing handled by our team."], ["head", "Continuous Support", "A dedicated team to help with operations, issues and growth, always on call."], ["mega", "Brand & Marketing", "Ride on the Blussit name with offers and campaigns that drive demand."], ["rep", "Repeat Revenue", "Subscription plans and society packages turn one-time customers into regulars."]];
    sg.forEach(([i, b, d], n) => { const x = 64 + (n % 4) * 332, y = 290 + Math.floor(n / 4) * 166, w = 314;
      card(s, x, y, w, 152, { name: "Support Card" });
      iconCircle(s, ic[i], x + 18, y + 16, 40);
      T(s, b, { x: x + 68, y: y + 16, w: w - 82, h: 40, fontSize: 13, bold: true, valign: "middle" });
      T(s, d, { x: x + 18, y: y + 64, w: w - 36, h: 80, fontSize: 11, color: C.text2 }); });
    R(s, { x: 64, y: 634, w: 1312, h: 76, shape: "round", fill: C.text1, radius: 20, name: "No Hassle Banner" });
    T(s, [{ text: "No hassle. Sit back and earn. ", options: { bold: true, color: C.accent1 } }, { text: "We bring the bookings and run the platform. You hire a captain and earn.", options: { color: C.background1 } }], { x: 94, y: 634, w: 1252, h: 76, fontSize: 15, valign: "middle" });
  }

  // ===== 11 WHY CHOOSE US =====
  { const s = pres.addSlide({ masterName: "CONTENT" });
    eyebrow(s, "10 · Why Blussit", 100);
    title(s, [K("Why Partner "), Y("With Blussit")]);
    sub(s, "Many franchise offers in this space promise a lot and deliver little. Here is how we are different.", 205);
    R(s, { x: 64, y: 258, w: 260, h: 44, shape: "round", fill: C.background1, radius: 12, name: "Header Spacer" });
    T(s, "WHAT PARTNERS NEED", { x: 64, y: 258, w: 260, h: 44, fontSize: 10, bold: true, color: C.text2, valign: "middle", charSpacing: 2 });
    R(s, { x: 340, y: 258, w: 500, h: 44, shape: "round", fill: C.accent4, radius: 12, name: "Others Header" });
    T(s, "OTHER FRANCHISE OFFERS", { x: 340, y: 258, w: 500, h: 44, fontSize: 10, bold: true, color: C.text1, valign: "middle", align: "center", charSpacing: 2 });
    R(s, { x: 856, y: 258, w: 520, h: 44, shape: "round", fill: C.accent1, radius: 12, name: "Blussit Header" });
    T(s, "BLUSSIT", { x: 856, y: 258, w: 520, h: 44, fontSize: 11, bold: true, valign: "middle", align: "center", charSpacing: 3 });
    const rows = [["Bookings", "Franchise is sold, but partners must find customers on their own", "Confirmed bookings assigned to your kit through our platform"],
      ["Returns", "No clear ROI model, only big claims", "A clear payback model: about 5 to 6 months at 90–100 washes"],
      ["Promises", "Big promises with nothing to verify", "A live business with 1000+ platform users and real prices"],
      ["Technology", "Manual follow-ups with no tracking", "Booking app, captain app and partner dashboard"],
      ["Support", "One-time handover, then you are alone", "Staff training and continuous support from our team"],
      ["Credibility", "Unclear registration and paperwork", "Government-registered LLP with a clear 70:30 revenue share"]];
    rows.forEach(([a, b, c], i) => { const y = 312 + i * 64;
      card(s, 64, y, 1312, 56, { radius: 12, name: "Compare Row" });
      T(s, a, { x: 84, y, w: 230, h: 56, fontSize: 14, bold: true, valign: "middle" });
      s.addImage({ data: icGray, x: X(352), y: X(y + 19), w: X(18), h: X(18), altText: "Not offered" });
      T(s, b, { x: 382, y, w: 440, h: 56, fontSize: 12, color: C.text2, valign: "middle" });
      R(s, { x: 868, y: y + 14, w: 28, h: 28, shape: "oval", fill: C.accent1, name: "Check" });
      s.addImage({ data: icW, x: X(874), y: X(y + 20), w: X(16), h: X(16), altText: "Offered by Blussit" });
      T(s, c, { x: 910, y, w: 450, h: 56, fontSize: 12, bold: true, valign: "middle" }); });
    note(s, "Comparison reflects general practices we have seen in the market and is not about any named company.", 706);
  }

  // ===== 12 JOURNEY =====
  { const s = pres.addSlide({ masterName: "CONTENT" });
    eyebrow(s, "11 · Partner Journey", 100);
    title(s, [K("From Conversation "), Y("To Earning")]);
    sub(s, "A simple four-step onboarding, with Blussit beside you at every stage.", 205);
    const st = [["1", "Talk To Us", "Call or WhatsApp. We explain the model and answer every question."], ["2", "Sign & Invest", "Sign the partnership agreement and make the one-time ₹2,00,000 investment."], ["3", "Hire & Train", "You hire one captain. We train them and hand over your kit."], ["4", "Go Live & Earn", "Bookings start flowing to your kit through the Blussit platform."]];
    s.addShape(pres.ShapeType.line, { x: X(150), y: X(310), w: X(1140), h: 0, line: { color: C.accent3, width: 2 } });
    st.forEach(([n, b, d], i) => { const x = 64 + i * 333, w = 313;
      card(s, x, 290, w, 190, { name: "Journey Step" });
      R(s, { x: x + 22, y: 290 - 0 + 18, w: 46, h: 46, shape: "oval", fill: C.accent1, name: "Step Number" });
      T(s, n, { x: x + 22, y: 308, w: 46, h: 46, fontSize: 16, bold: true, align: "center", valign: "middle" });
      T(s, b, { x: x + 22, y: 372, w: w - 44, h: 28, fontSize: 16, bold: true });
      T(s, d, { x: x + 22, y: 404, w: w - 44, h: 70, fontSize: 12, color: C.text2 }); });
    T(s, "WHO THIS IS FOR", { x: 64, y: 508, w: 400, h: 22, fontSize: 11, bold: true, color: C.accent2, charSpacing: 3 });
    const who = ["Entrepreneurs who want a managed, low-hassle business", "Investors looking for a quick-payback operating model", "Local business owners adding a new revenue line", "Anyone with ₹2,00,000 who can hire one captain"];
    who.forEach((t, i) => { const x = 64 + (i % 2) * 666, y = 540 + Math.floor(i / 2) * 78;
      card(s, x, y, 646, 66, { radius: 14, name: "Audience Card" });
      R(s, { x: x + 20, y: y + 19, w: 28, h: 28, shape: "oval", fill: C.accent1, name: "Check" });
      s.addImage({ data: icW, x: X(x + 26), y: X(y + 25), w: X(16), h: X(16), altText: "check" });
      T(s, t, { x: x + 66, y, w: 560, h: 66, fontSize: 13, bold: true, valign: "middle" }); });
  }

  // ===== 13 CLOSING / CONTACT =====
  { const s = pres.addSlide({ masterName: "CONTENT_TALL" });
    s.addImage({ path: A + "go.png", x: X(840), y: 0, w: X(600), h: 7.5, altText: "Blussit captain polishing a black car" });
    eyebrow(s, "Let's Talk", 100);
    title(s, [K("Let's Build Blussit\n"), Y("In Your City")]);
    card(s, 64, 288, 740, 84, { fill: C.text1, line: null, radius: 18, name: "LLP Card" });
    iconCircle(s, ic.award, 86, 308, 44, C.accent1);
    T(s, [{ text: "Government-registered LLP. ", options: { bold: true, color: C.accent1 } }, { text: "Blussit operates as a Limited Liability Partnership registered with the Government of India.", options: { color: C.background1 } }], { x: 146, y: 288, w: 640, h: 84, fontSize: 13, valign: "middle" });
    const ct = [["CALL / WHATSAPP", "+91 89622 88774", "tel:+918962288774"], ["EMAIL", "contact.blussit@gmail.com", "mailto:contact.blussit@gmail.com"], ["WEBSITE", "www.blussit.com", "https://www.blussit.com"], ["INSTAGRAM", "@blussitwash", "https://www.instagram.com/blussitwash/"], ["FACEBOOK", "Blussit on Facebook", "https://www.facebook.com/people/Blussit/61593594339671/"], ["YOUTUBE", "@Blussit", "https://www.youtube.com/@Blussit"]];
    ct.forEach(([a, b, u], i) => { const y = 396 + i * 44;
      if (i > 0) dash(s, 64, y - 4, 740);
      T(s, a, { x: 64, y, w: 200, h: 38, fontSize: 10, bold: true, color: C.accent2, valign: "middle", charSpacing: 2 });
      T(s, [{ text: b, options: { hyperlink: { url: u, tooltip: b }, color: C.text1 } }], { x: 270, y, w: 520, h: 38, fontSize: 15, bold: true, valign: "middle" }); });
    card(s, 910, 560, 480, 150, { line: null, radius: 20, name: "Tagline Card" });
    s.addImage({ path: A + "logo.png", x: X(940), y: X(584), w: X(180), h: X(23.5), altText: "Blussit logo" });
    T(s, "Premium Car Wash At Your Doorstep", { x: 940, y: 626, w: 420, h: 30, fontSize: 15, bold: true });
    T(s, "No hassle. Sit back and earn.", { x: 940, y: 660, w: 420, h: 26, fontSize: 12, color: C.text2 });
    note(s, "Franchise terms are subject to the final partnership agreement. Prices are indicative Indore ranges. Earnings shown are projections and not a guarantee of returns.", 702, 740);
  }

  await pres.writeFile({ fileName: "Blussit-Franchise-Partner.pptx" });
  await applyTheme("Blussit-Franchise-Partner.pptx", THEME);
  console.log("written");
})();
