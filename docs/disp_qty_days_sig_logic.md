# Disp Qty, Days, and SIG — Decision Logic

This document explains, in plain language, how the automation decides the final values for
**Dispense Quantity (Disp Qty)**, **Days Supply**, and **SIG (Signa / dosing instruction)**
when uploading a prescription to Kroll. All of this lives in
`automation_engine/kroll_upload_prescription.py` inside the helper
`_rx_usage_update(rx_data, pack_size, existed_rx, drug_changed)`, which is called from
`_step5__select_rx`.

The goal of this stage is two-fold:

1. **Compute** the right Qty / AuthQty / Days and decide whether the SIG actually has to be
   re-typed.
2. **Type** those values into the Kroll Drop-Off form (SIG field, Disp Qty, Auth Qty / Refills,
   Days, Rx Status, optional Rx Date, Comment).

---

## 1. Inputs that drive the decision

| Source | Field | Purpose |
|---|---|---|
| `rx_data` (the new prescription) | `Quantity` | The *requested* dispense qty. |
| `rx_data` | `Refills` | Number of refills. Defaults to `0`. |
| `rx_data` | `AuthorizedQuantity` | Total authorized. Optional — recomputed if blank. |
| `rx_data` | `Days` | Days supply. Defaults to `30`. |
| `rx_data` | `PackSize` (boolean) | Whether the drug must be dispensed in whole packs. |
| `rx_data` | `Form` | Form (`tablet`, `capsule`, `liquid`, …). Used to decide if qty can be auto-adjusted. |
| `rx_data` | `Sig-Instruction` | The dosing instruction text. |
| `rx_data` | `Dosage` | Daily dose count. Used in nursing-home math. |
| `rx_data` | `Rx-Status` | `"auto"` / `"fill"` / `"unfill"`. |
| `pack_size` (number) | — | Pack size of the *finally selected* drug. Read from the Drug Profile in the prior step. |
| `existed_rx` | `Due` | The "Due" field from the historical Rx (used to decide fill vs unfill). |
| `drug_changed` (bool) | — | True if `_select_rx` changed the drug; controls whether we read current usage. |
| `self.patient_info` | `in_nursing_home`, `age` | Drives bubble-pack adjustments and "TAKE → GIVE" wording. |
| `self.pr_data` | `Rx-Date` | Optional date stamped on the Rx. |
| `self.check_qty_change_needed` | flag | Allow Kroll's existing qty to be kept for non-tablet forms. |
| `self.fill_rx_date` | flag | Whether to type a date into the Rx-Date field. |
| `self.element_pos` | `disp_qty`, `auth_qty` | Cached screen coordinates of those fields. |
| `self.wait_for` | `finalize_rx` | Sleep duration after typing the comment. |
| `curr_usage` (read from Kroll) | `sig`, `qty`, `days` | The Rx's *current* values, copied off the form via `_get_current_usage_data`. |

`curr_usage` is `{"sig":"", "qty":0.0, "days":0}` whenever `drug_changed=True` — there is no
point reading the old values when the drug itself just changed.

---

## 2. Step-by-step computation

### 2.1 Compute the dispense Qty

1. Start with `qty = float(rx_data["Quantity"])`.
2. **PackSize round-up** — only if `rx_data["PackSize"]` is truthy *and* `pack_size > 0`:
   - `new_disp_qty = qty / pack_size`.
   - If it divides exactly, use `max(1, int(new_disp_qty))` (at least one pack).
   - Otherwise, ceiling: `int(new_disp_qty) + 1`.
   - Set `qty = new_disp_qty * pack_size`, formatted to 2 decimals.
   - **Why**: Kroll cannot dispense a fractional pack — we round *up* so the patient always
     gets at least the requested quantity.

### 2.2 Compute Refills and Auth Qty

1. `refills = rx_data.get("Refills", 0)`.
2. `auth_qty = rx_data.get("AuthorizedQuantity", "")`.
3. Recompute `auth_qty = (refills + 1) * qty` if either:
   - it was missing/empty, **or**
   - `PackSize` was on (because qty was just rounded — the supplied auth_qty may no longer
     be consistent with the rounded qty).

### 2.3 Default Days

`days = rx_data.get("Days", 30)`.

### 2.4 Read current Kroll values (`_get_current_usage_data`)

If `drug_changed=False`:

- Press **Ctrl+D** to focus the drug field, **Tab** to the SIG, **Copy** (Ctrl+C) → read SIG
  from the clipboard via `pyperclip.paste()`.
- Click `disp_qty` (or Tab) → Copy → read current Qty.
- Tab twice to days → Copy → read current Days.

If `drug_changed=True`, returns zeros and the rest of the SIG-decision logic naturally falls
through to "needs to be retyped".

### 2.5 Nursing-home (bubble-pack) adjustments

Trigger: `self.patient_info["in_nursing_home"] is True` **and** `rx_data["PackSize"]` is
falsy (we don't bubble-pack when the user explicitly asked to dispense by pack).

1. Append `"Bubble Pack."` to `rx_comment`.
2. If `curr_usage["days"]` is missing or zero, switch the comment to
   `"Review Bubble Pack."` and use `calendar.monthrange(today.year, today.month)[1]`
   (the number of days in the current month) as the bubble-pack period.
3. Read `dosage = int(rx_data.get("Dosage", 1) or 1)` — daily dose count.
4. Strip non-digits out of `curr_usage["days"]` to get `bubble_pack_days`.
5. **Cap qty**: if `qty >= bubble_pack_days`, force `qty = bubble_pack_days * dosage`.
6. **Cap days**: if `days >= bubble_pack_days`, force `days = bubble_pack_days`.

The intent: in nursing homes, drugs are dispensed in monthly bubble packs and the qty/days
should match that monthly cadence regardless of what the upstream prescription said.

### 2.6 Decide whether the SIG must be retyped (`change_sig`)

Cast everything to consistent types: `qty = float(qty)`, `auth_qty = float(auth_qty)`,
`days = int(days)`. Set `change_sig = True` (default: yes, retype).

Compute three daily-dose ratios (3-decimal precision):

- `current_daily_dose = curr_qty / curr_days` (with `curr_days = curr_usage["days"] or 1`)
- `new_daily_dose     = qty / days`           (0 if days == 0)
- `auth_daily_dose    = auth_qty / days`      (0 if days == 0)

Decision tree:

1. **If `current_daily_dose == new_daily_dose`** → `change_sig = False`.
   The patient is already taking the same dose per day. No need to retype the SIG.
2. **Else if `current_daily_dose == auth_daily_dose`** → `change_sig = False`.
   The new request only changes how much is *dispensed*, not the daily dose; the existing
   SIG is still valid.
3. **Else** (still wanting to change) — try one more rescue path:
   - `same_days = round(curr_days) == days`.
   - `qty_changeable = Form does not contain "tablet" / "caplet" / "capsule"`. The idea:
     for solid pill forms, qty must match what was prescribed (you can't half-fill tablets);
     but for liquids/creams, the prior Kroll qty is acceptable.
   - If `self.check_qty_change_needed and same_days and qty_changeable`:
     - Snap `qty = curr_qty` (keep what Kroll already had).
   - Recompute `same_qty = round(curr_qty, 3) == round(qty, 3)`.
   - If `same_qty and same_days` → `change_sig = False`.

### 2.7 Type the SIG into Kroll

If `change_sig`:

1. Read the SIG text: `rx_data.get("Sig-Instruction", " ") or " "`.
2. **Pediatric word-swap**: if `patient_info["age"] <= 14`, replace `"TAKE"` with `"GIVE"`.
3. Press Ctrl+D → Tab → Ctrl+A (select all) → type the SIG (interval 0.03s/char).
4. Verify Drop Off is still the active screen (`_get_current_screen(["drop_off"])`); abort
   with a friendly message if not.

If not changing the SIG:

1. Append `" Review SIG.;"` to `rx_comment` (so a human can spot-check it later).
2. Press Ctrl+D → Tab to advance focus past the SIG field.

Sleep briefly to let Kroll settle.

### 2.8 Type Disp Qty, Auth Qty / Refills, Days

- **Disp Qty**: Click `element_pos["disp_qty"]` if known, otherwise Tab. Ctrl+A. Type `qty`. Tab. Sleep 0.5s.
- **Auth Qty / Refills**: If `element_pos["auth_qty"]` is configured, click it, Ctrl+A, type `auth_qty`. Otherwise (older Kroll layout) Tab to refills, Ctrl+A, type `refills`.
- **Days**: Tab → Ctrl+A → type `days`.

### 2.9 Rx-Status (separate but typed in this same flow)

- Read `rx_status = rx_data.get("Rx-Status", "auto").lower()`.
- **Auto mode**: default to `"fill"`. If `existed_rx` has a `Due` field and the value is
  not blank and contains no `-` (i.e. it's *not* a date but rather something like a refill
  count or "0"), switch to `"unfill"`.
- Tab twice and type each character of the status string letter-by-letter (so Kroll's
  combo-box autocomplete picks the matching status).

### 2.10 Optional Rx-Date

If `self.fill_rx_date` is on: Tab into the date field. Parse `pr_data["Rx-Date"]` using
`dateutil.parser.parse(..., dayfirst=True)`; on failure, fall back to today. Reformat to
`ddmmyyyy` (slashes stripped) and type. Tab out. Otherwise, Tab twice to skip.

### 2.11 Comment

1. Push `"<DrugName>: <rx_comment minus 'AI-Filled;'>"` onto `self.status_response` (the
   per-drug status list returned to the caller).
2. **Scrub DIN entries**: Split `rx_comment` by `;`, drop any segment that contains `DIN`
   (case-insensitive, word-bounded), rejoin.
3. Type the filtered comment into the comment field.
4. Reset `self.rx_comment = "AI;"` for the next Rx.
5. Sleep `self.wait_for["finalize_rx"]`.

Return `True`.

---

## 3. Components and their roles

| Component | Role in this decision |
|---|---|
| `rx_data` | Source of truth for what was *requested*. |
| `pack_size` (from `_get_drug_profile_data`) | Used to round Disp Qty up to whole packs. |
| `_get_current_usage_data` | Reads the Rx's *current* SIG / Qty / Days from Kroll via clipboard so we can tell whether the user actually changed anything meaningful. |
| `existed_rx["Due"]` | Decides `fill` vs `unfill` in auto mode. |
| `patient_info["in_nursing_home"]` | Triggers bubble-pack capping of Qty and Days. |
| `patient_info["age"]` | Pediatric SIG wording (TAKE → GIVE). |
| `rx_data["Form"]` | Decides whether qty can be silently kept-as-is for non-pill forms. |
| `self.check_qty_change_needed` | Master switch for the "keep current qty" rescue path in §2.6. |
| `self.fill_rx_date` | Whether to type the Rx date. |
| `self.element_pos[...]` | Cached coordinates of `disp_qty` / `auth_qty` fields, used for direct clicks (faster and safer than Tab-walking). |
| `self.wait_for["finalize_rx"]` | Final settle delay before the next step. |
| `self.rx_comment` | Accumulator string of human-readable annotations (`"AI;"`, `"Bubble Pack.;"`, `"Review SIG.;"`, `"Dosage Changed;"`, copy-over notes, etc.). |
| `self.status_response` | Per-drug summary list returned upward. |
| `self.ui_action` | All keyboard / mouse / clipboard primitives. |

---

## 4. Per-field breakdown — what affects only Disp Qty, only Days, only SIG

This section isolates each field. For each one, you'll see only the inputs, decisions, and
operations that touch *that* field — useful when you only care about, say, "why did the
Disp Qty come out as 60 here?" without wading through SIG logic.

### 4.1 Things that affect ONLY Disp Qty

**Inputs used:**

- `rx_data["Quantity"]` — the requested raw qty.
- `rx_data["PackSize"]` (boolean) — turns on pack rounding.
- `pack_size` (number) — pack size of the finally-selected drug, read from Drug Profile.
- `rx_data["Form"]` — only used to gate the "keep current qty" rescue (tablet/caplet/capsule
  excluded). Note: this is shared with the SIG decision because the rescue *also* changes
  whether SIG is retyped, but the qty mutation itself is qty-specific.
- `self.check_qty_change_needed` — master flag for that rescue.
- `curr_usage["qty"]` (read from Kroll) — used only by the rescue path to overwrite qty.
- `self.element_pos["disp_qty"]` — coordinates of the Disp Qty field (faster click vs Tab).

**Decisions made:**

1. **PackSize round-up** — if `PackSize` and `pack_size > 0`:
   `qty = ceil(qty / pack_size) * pack_size`, with a `max(1, …)` floor of one whole pack.
2. **Nursing-home cap** — if `in_nursing_home` and **not** `PackSize`:
   `if qty >= bubble_pack_days: qty = bubble_pack_days * dosage`.
3. **"Keep current qty" rescue** — only fires if all of:
   `change_sig` still True, `same_days`, form is *not* tablet/caplet/capsule,
   and `check_qty_change_needed`. When it fires: `qty = curr_qty` (the current Kroll value).

**Operations on the screen:**

- Click `element_pos["disp_qty"]` (or Tab if not configured).
- Ctrl+A → write `qty` → Tab → sleep 0.5s.

**Things that look qty-related but don't actually move ONLY qty:**

- `auth_qty` recomputation depends on the final `qty` but is its own field (see §4.4 below).
- `Refills` is an input to auth_qty, never to qty itself.

---

### 4.2 Things that affect ONLY Days

**Inputs used:**

- `rx_data["Days"]` — the requested days supply (default 30).
- `self.patient_info["in_nursing_home"]` — gates the nursing-home cap.
- `curr_usage["days"]` — used as the bubble-pack period when in nursing home.
- `calendar.monthrange(today.year, today.month)[1]` — fallback days-in-month when
  `curr_usage["days"]` is missing/zero.

**Decisions made:**

1. **Default** — `days = rx_data.get("Days", 30)`.
2. **Nursing-home cap** — if `in_nursing_home` and not `PackSize`:
   - `bubble_pack_days = digits-only(curr_usage["days"])`, falling back to days-in-current-month.
   - `if days >= bubble_pack_days: days = bubble_pack_days`.
3. **Type cast** — `days = int(days)` before any comparison.

**Operations on the screen:**

- Tab to the days field → Ctrl+A → write `days`.

**Things that read days but don't change days:**

- `same_days = round(curr_days) == days` is consumed by the SIG decision; it does *not*
  modify `days`.
- The daily-dose ratios (`qty/days`, `auth_qty/days`) are SIG inputs only.

---

### 4.3 Things that affect ONLY SIG

**Inputs used:**

- `rx_data["Sig-Instruction"]` — the dosing instruction text to type.
- `self.patient_info["age"]` — pediatric word swap (≤14 → "TAKE" → "GIVE").
- `drug_changed` (bool) — when True, `curr_usage` is zeroed out, which forces
  `change_sig=True` because no equality check can succeed.
- `curr_usage["qty"]`, `curr_usage["days"]` — read once, used to compute
  `current_daily_dose`. Used only here.
- `qty`, `days`, `auth_qty` — used to compute `new_daily_dose` and `auth_daily_dose`. They
  feed *into* the SIG decision but are not themselves changed by it (except for the
  rescue path, which is described under Disp Qty).
- `rx_data["Form"]` — gates the rescue path (which can flip `change_sig`).
- `self.check_qty_change_needed` — same gate.

**Decisions made (`change_sig` resolution, in order):**

1. Default `change_sig = True`.
2. If `current_daily_dose == new_daily_dose` → `change_sig = False`.
3. Else if `current_daily_dose == auth_daily_dose` → `change_sig = False`.
4. Else apply rescue: if same_days + non-pill form + flag, set `qty = curr_qty`, then if
   `same_qty and same_days` → `change_sig = False`.

**Pediatric word swap:**

- If `patient_info["age"] <= 14`: `sig = sig.replace("TAKE", "GIVE")`. Plain string
  replace — case-sensitive and one-directional. If the SIG already says "GIVE" it is
  unchanged.

**Operations on the screen:**

- If `change_sig=True`:
  - Ctrl+D → Tab → Ctrl+A → `write_text(sig, interval=0.03)`.
  - Verify Drop Off via `_get_current_screen(["drop_off"])`. Abort with friendly message
    if it isn't.
- If `change_sig=False`:
  - Append `" Review SIG.;"` to `rx_comment`.
  - Ctrl+D → Tab (skip past SIG without retyping).

**Things SIG never affects:**

- `qty`, `days`, `auth_qty`, `refills`, `rx_status`, `rx_date`, `comment` — none of these
  depend on whether the SIG is retyped or not. The `Review SIG.` annotation goes into the
  comment accumulator, but that's a comment-side write, not a change to the SIG itself.

---

### 4.4 Quick comparison table

| Aspect | Disp Qty | Days | SIG |
|---|---|---|---|
| Source field | `rx_data["Quantity"]` | `rx_data["Days"]` (default 30) | `rx_data["Sig-Instruction"]` |
| Mutated by PackSize? | ✅ ceiling round-up | ❌ | ❌ |
| Mutated by nursing-home? | ✅ `bubble_pack_days * dosage` | ✅ capped at `bubble_pack_days` | ❌ (nursing only annotates rx_comment) |
| Mutated by current-Kroll-value rescue? | ✅ may snap to `curr_qty` | ❌ | ❌ |
| Modified by patient age? | ❌ | ❌ | ✅ TAKE→GIVE if age ≤ 14 |
| Re-typing decision driver | always typed | always typed | controlled by `change_sig` |
| Reads from clipboard via Ctrl+C? | only the *current* Kroll value (rescue input) | only the *current* Kroll value (rescue input) | only the *current* Kroll value (informational; not used directly in equality) |
| Skip path | none | none | when daily dose matches → "Review SIG." |
| Failure abort | none | none | post-typing Drop Off lost → returns False |
| Field locator | `element_pos["disp_qty"]` (click) or Tab | Tab-walked | Ctrl+D + Tab |

---

## 5. Decision flowchart (Disp Qty + Days + SIG)

```
Disp Qty
────────
qty = rx_data.Quantity
   │
   ▼
PackSize on AND pack_size>0 ?
   ├─ yes → qty = ceil(qty / pack_size) * pack_size
   └─ no  → keep qty
   │
   ▼
in_nursing_home AND not PackSize ?
   ├─ yes →
   │     bubble_pack_days = curr_days  (or days-in-current-month if missing)
   │     if qty >= bubble_pack_days  → qty = bubble_pack_days * dosage
   │     if days >= bubble_pack_days → days = bubble_pack_days
   └─ no → keep qty / days

Days
────
days = rx_data.Days  (default 30)
       (capped above in nursing-home branch)

Auth Qty
────────
auth_qty = rx_data.AuthorizedQuantity
   │
   ▼
empty OR PackSize on ?
   ├─ yes → auth_qty = (refills + 1) * qty
   └─ no  → keep as supplied

SIG  ── change_sig?  (default True)
─────────────────────────────────
current = curr_qty / curr_days
new     = qty / days
authDD  = auth_qty / days
   │
   ▼
current == new ?
   ├─ yes → change_sig = False
   └─ no →
       current == authDD ?
       ├─ yes → change_sig = False
       └─ no →
           same_days AND form is not tablet/caplet/capsule
           AND check_qty_change_needed ?
           ├─ yes → qty = curr_qty
           └─ no  → keep qty
           │
           ▼
           same_qty AND same_days ?
           ├─ yes → change_sig = False
           └─ no  → change_sig = True

Type SIG?
─────────
change_sig = True →
    sig = rx_data["Sig-Instruction"]
    age <= 14  → replace TAKE with GIVE
    Ctrl+D, Tab, Ctrl+A, type sig
    confirm Drop Off (else abort)
change_sig = False →
    rx_comment += "Review SIG."
    Ctrl+D, Tab  (skip past SIG field)
```

---

## 5. Worked examples

### Example A — Tablet, simple refill, no changes

- `rx_data`: Quantity=30, Refills=2, Days=30, Form="TAB (Tablet)", PackSize=False.
- Kroll currently has Qty=30, Days=30 (drug not changed → values read).
- No nursing home.

Steps:
- qty = 30. PackSize off → no rounding.
- auth_qty empty → (2+1)*30 = 90.
- Nursing home off → no bubble cap.
- current_daily_dose = 30/30 = 1.0; new_daily_dose = 1.0 → **same** → `change_sig=False`.
- Result: `"Review SIG.;"` appended, qty=30, auth=90, days=30 typed.

### Example B — Liquid where qty differs but daily dose matches

- New: Quantity=150ml, Days=30 → 5/day.
- Current: Qty=300ml, Days=60 → 5/day.
- Form = "Suspension".

- current_daily_dose = 5; new_daily_dose = 5 → equal → `change_sig=False`.
- SIG kept; qty/auth/days still typed (150 / 450 / 30).

### Example C — Tablet, 30 became 90 (real change)

- New: Qty=90, Days=90, Form="Tablet". Current Qty=30, Days=30.
- current = 1, new = 1 → equal → `change_sig=False`. SIG kept.
- (This is the auth_daily_dose / current_daily_dose comparison correctly recognising that
  the *daily dose* is unchanged even though both qty and days tripled.)

### Example D — Cream, 30g → 60g, days change

- Form = "Cream". Current 30g/30d. New 60g/15d. check_qty_change_needed=True.
- current = 1, new = 4 → different.
- auth_daily_dose differs too.
- same_days? 30 vs 15 → no.
- Rescue path: `same_days` is False, so skipped.
- same_qty? no. → `change_sig=True`.
- Result: SIG retyped, qty=60, days=15.

### Example E — Cream, qty changes, days same

- Form = "Cream". Current 30g/30d. New 60g/30d. check_qty_change_needed=True.
- current = 1, new = 2 → different.
- same_days? yes. qty_changeable? yes (cream).
- Rescue: `qty = curr_qty = 30`.
- same_qty? yes, same_days? yes → `change_sig=False`.
- Result: SIG kept, qty=30, days=30 (so the Rx pulls the current cream-tube usage forward).

### Example F — PackSize-only drug (e.g. inhaler), Qty=2, pack_size=1

- Quantity=2, pack_size=1. New_disp_qty = 2/1 = 2 (exact). qty = 2.
- Refills=5 → auth_qty = 6*2 = 12.
- Nursing home: irrelevant when PackSize is on.
- SIG decision proceeds as usual.

### Example G — Nursing home, monthly cycle, missing current days

- in_nursing_home=True, PackSize=False.
- curr_usage["days"] = 0 → message switches to "Review Bubble Pack."; bubble_pack_days =
  days in current month (e.g. 30 for April 2026).
- Dosage=2, qty=120, days=90.
- qty (120) >= 30 → qty = 30 * 2 = 60.
- days (90) >= 30 → days = 30.
- Then SIG decision runs against (qty=60, days=30, dosage=2/day).

---

## 6. Failure / abort paths in this stage

| Where | Trigger | Effect |
|---|---|---|
| §2.7 Type SIG | After typing SIG, `_get_current_screen` no longer reports `drop_off` | Sets `response_message = "Something went wrong during or after SIG writing. Please try again."` and returns `False`. |

All other sub-steps (qty/days/auth/status/date/comment) type-and-continue without explicit
verification — the assumption is the SIG check above already proved we're on the right
screen, and the subsequent Save (`Ctrl+S`) in `_step5__select_rx` handles the final
verification via the `rx_dropoff_form` popup check.

---

## 7. Edge-case rules to remember

1. **`PackSize` always wins over user-supplied Qty** — even an exact value gets routed
   through the round-up (with `max(1, …)` floor of one pack).
2. **`PackSize` also forces auth_qty recompute**, regardless of whether the user supplied
   one — because the user's number was for the un-rounded qty.
3. **Bubble-pack capping is skipped when `PackSize` is on** — the two are
   mutually-exclusive dispensing modes.
4. **For tablets/caplets/capsules**, qty is *not* allowed to be silently kept; the
   rescue path in §2.6 only applies to non-pill forms.
5. **When `drug_changed=True`**, the SIG is *always* retyped (since `curr_*` are zeros and
   no equality check can succeed). This is intentional — a different drug needs a fresh SIG.
6. **TAKE→GIVE pediatric replacement** is purely textual; if the SIG already says "GIVE"
   it stays "GIVE".
7. **`Rx-Status="auto"` → `unfill`** only when the existing Due value is non-empty *and*
   contains no `-`. Real dates always contain `-`, so a date-shaped Due means `fill`.
8. **DIN segments are scrubbed from comments** — so missing-DIN diagnostics never leak
   into the customer-facing Rx record. They still surface in `status_response` for
   internal logs.
