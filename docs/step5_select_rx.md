# Step 5 — Select Rx (`_step5__select_rx`)

This document explains, in plain language, what happens inside the `_step5__select_rx` method
in `automation_engine/kroll_upload_prescription.py`. This is the step where the automation,
while sitting on the Kroll **Drop Off** screen, picks the correct prescription (Rx),
optionally copies an existing one from the patient profile, optionally swaps to a generic
equivalent, and finally fills in usage data (SIG, quantity, refills, days, status, comment)
and saves the Rx.

The method is long. To make it easy to follow, this document is split into:

1. **Top-level walkthrough of `_step5__select_rx`** — what the method itself does, line by line.
2. **Detailed sub-function descriptions** — what each helper called from inside it does.

---

## 1. Top-level walkthrough of `_step5__select_rx(rx_data)`

The method receives a `rx_data` dictionary that describes the Rx the user wants to upload
(brand name, generic name, strength, form, quantity, refills, etc.). It returns `True` on
success and `False` on any blocking issue (sets `self.response_message` with a user-facing
explanation in that case).

### 1.1 Input normalization (data clean-up before doing UI work)

1. **Normalize strength** — Lowercases and removes spaces from `rx_data["Strength"]`
   (e.g. `"500 MG"` → `"500mg"`) so later similarity checks aren't tripped up by formatting.
2. **Force tablet form for special drugs** — Combines BrandName + GenericName, lowercases it,
   and:
   - If the drug is `ramipril`, OR
   - If the form contains `caplet`,
   then it forces `rx_data["Form"] = "TAB (Tablet)"`. This is a known business rule:
   ramipril and caplets are treated as tablets in Kroll.
3. **Compute base form code** — Extracts the first word of the Form string and uppercases it
   (e.g. `"TAB (Tablet)"` → `"TAB"`). Stored in `rx_form_base`.
4. **Default `InterchangableForms`** — If the field is missing or not a list, set it to
   `[rx_form_base]` (or empty list if there is no form). This list is later used to decide
   which forms are acceptable substitutes.
5. **Fill BrandName / GenericName fallbacks** — If either one is empty, copy the other so the
   later search functions always have something to work with.
6. Prints `rx_data` (debug dump).

### 1.2 Confirm we are on the Drop Off screen

- Calls `_get_current_screen(looking_for=["drop_off"], action_cmd="f11", repeat_action=True)`.
  This presses **F11** repeatedly until the Drop Off screen is detected (or it gives up).
- If we are not on Drop Off, it sets a friendly `response_message` and returns `False`.
  Nothing else can work outside Drop Off.

### 1.3 Remove a previously selected drug, if any

- Reads the active window's content via `windows_operator.get_active_window_info()`.
- Looks for a button labeled **"Don't Add"** (partial match) using
  `filter_controls_by_text`.
- If that button exists, it means a drug is currently attached to this Rx, so the
  automation clicks it (using `get_control_midpoint` for the click coordinates) and waits
  briefly. This clears the slot before we attach a new drug.

### 1.4 Try to copy from an existing patient Rx

- Calls `_select_existed_rx(rx_data)`. This sub-routine opens the patient profile (F3),
  filters the patient's Rx list for the same drug, picks the best match using priority,
  form, name and strength similarity, presses `Y` (confirm copy-over), and brings us back
  to Drop Off. It returns:
  - `sub_step_status` (False if something went wrong, e.g. table couldn't be parsed),
  - `existed_rx` (a dict describing the chosen historical Rx, or empty if none).
- If `sub_step_status` is False, the whole step aborts.
- Otherwise it logs the chosen `existed_rx`.

### 1.5 Detect "refill/copy already exists" message

- Calls `_find_words_positions(["a refill/copy to new todo item already exists for this rx"], [1, 2])`
  to OCR the screen and check grids 1 and 2.
- If the phrase is found anywhere, the automation:
  - Logs and stores a user-facing message: `"<BrandName> — Refill/Copy already exists for this Rx."`
  - Presses **Space** to dismiss,
  - Returns `False`. We can't proceed because a duplicate todo is already queued.

### 1.6 Re-select the doctor if the copy-over has a different one

- If `existed_rx` is not empty:
  - Reads `existed_rx["Doctor"]` and the patient's intended doctor first/last name from
    `self.pr_data["Doctor-Details"]`.
  - Builds `doc_name = "Last,First"` and computes
    `doc_similarity = _words_similarity(existed_doctor, doc_name, "Doctor")`.
  - If similarity is **below 0.50** (the historical doctor doesn't look like the requested
    one), it calls `_step3__select_doctor()` to re-select the correct doctor on this Rx.
  Otherwise, it leaves the copied-over doctor in place.

### 1.7 Select / change the drug on this Rx

- Calls `_select_rx(rx_data, existed_rx)`. This is the heavy lifter that:
  - Decides whether the existing drug actually needs to be replaced (by comparing
    strengths via `pharmacy_drugs.get_by_din`),
  - Searches Kroll's drug database with Ctrl+D (drug search),
  - Picks the best row from the result table using a weighted
    Name/Strength/Form similarity score,
  - Optionally opens the **Drug Formulary** (Alt+G) to pick a generic equivalent based on
    the chosen `SelectBy` mode (regular / brand / generic / priority),
  - Reads the drug profile to pull the **Pack Size** if `rx_data["PackSize"]` was requested.
  - Returns `(ok, pack_size, drug_changed)`.
- If `ok` is False, the step aborts.

### 1.8 Update SIG / Quantity / Refills / Days / Status / Comment

- Calls `_rx_usage_update(rx_data, pack_size, existed_rx, drug_changed)`. This:
  - Computes the dispense quantity (rounded up to whole packs if `PackSize` is on),
  - Computes the authorized quantity from `(refills + 1) * qty` if not provided,
  - For nursing-home patients, adjusts qty/days to a bubble-pack month,
  - Reads the current SIG/qty/days from Kroll (only if drug wasn't changed) to decide
    whether the SIG actually needs to be re-typed,
  - Types the SIG, qty, auth qty / refills, days,
  - Sets the Rx status (`fill` / `unfill` based on the existing Due value),
  - Optionally types the Rx date,
  - Writes the accumulated `rx_comment` (with DIN entries scrubbed) into the comment field,
  - Resets `rx_comment` to `"AI;"`.
- If it returns `False`, the step aborts.

### 1.9 Save the Rx

- Presses **Ctrl+D** to refocus the drug field, then **Ctrl+S** to save.
- Sleeps for `self.wait_for["save_rx"]` to let Kroll commit.
- Calls `_handle_pop_up_windows(only=["rx_dropoff_form"])` to close any auto-popping
  Drop Off form. If such a popup *does* appear, it's interpreted as "this Rx already
  exists as a refill/copy", so the method sets the same friendly message and returns `False`.

### 1.10 Done

Returns `True`.

---

## 2. Sub-function reference (everything called from inside `_step5__select_rx`)

These are the helpers `_step5__select_rx` calls, in roughly the order they're used.

### 2.1 `_get_current_screen(looking_for, action_cmd=None, repeat_action=False, retry=...)`

- Takes a list of expected screen names (e.g. `["drop_off"]`) and tries to detect which
  screen Kroll is currently showing.
- If `action_cmd` is given (here `"f11"`) and `repeat_action=True`, it will press the key
  repeatedly between checks to *force* navigation to the wanted screen.
- Returns the matched screen name (or something else if not found). Used here both to
  arrive on Drop Off and to verify we're back on it after sub-actions.

### 2.2 `windows_operator.get_active_window_info()`

- Returns a dict describing the currently focused Windows window: title, geometry, and a
  flattened `window_content` list of UI controls (label text + bounding boxes).
- Used here to look at the Drop Off form's controls.

### 2.3 `filter_controls_by_text(controls, labels, partial_match=...)`

- Filters a list of UI controls returned by `get_active_window_info`, keeping only those
  whose text matches any of the supplied `labels` (partial match if requested).
- Used here to find a `"Don't Add"` button if a drug is currently attached.

### 2.4 `get_control_midpoint(control)`

- Calculates the absolute screen `(x, y)` of the center of a control. It adds the Kroll
  window's `(win_x, win_y)` offset to the control's relative `(x + w/2, y + h/2)`.
- Result is passed to `ui_action.click_at`.

### 2.5 `_select_existed_rx(rx_data)`

This is one of the biggest helpers; it tries to find an Rx in the **patient profile** that
matches `rx_data` and copy it forward.

Steps it performs:

1. **Open patient profile**: Press **F3**, verify with `_get_current_screen(["patient_profile"])`,
   handle any `patient_alert` popups via `_handle_pop_up_windows`.
2. **Filter the All-Rx list** via the inner helper `_get_patient_filtered_rxs(rx_search)`:
   - Press Shift+F3 → Alt+O → F to open the filter dialog.
   - Type the filter string (`rx_search`).
   - Tab twice and press Space to apply.
   - Loops up to `self.default_retry` times, screenshotting and comparing the lower half of
     consecutive screenshots; once the screen stabilizes (similarity unchanged between two
     iterations), the table has finished loading.
   - Calls `get_table_grid()` + `UIAnalysis.extract_table_data("patient_drug")` to parse
     the filtered rows.
3. **Choose a search keyword**:
   - Default: filter by GenericName (or just first word/before-slash if
     `full_rx_in_copy_over` is False).
   - If `Status == "Not-Found"`, additionally collapse to `_first_word(rx_name)`.
   - If the generic search returns nothing, retry with BrandName.
4. **Build unique drug records** out of the filtered rows:
   - Normalize each row's DIN (digits only, zero-padded to 8).
   - Look up the drug in the local pharmacy DB via `pharmacy_drugs.get_by_din`. Prefer an
     inactive variant if present (because the patient's historical Rx might be on an
     inactive product).
   - If DB lookup fails, attempts to derive name+strength from the OCR'd row using
     `split_drug_string`. Records DIN as missing.
   - Determine a "status reference" tag (`SRef`) for the row using fuzzy matching against
     `self.patient_profile_drug_status` — values like `copied`, `inact`, `transferred`, etc.,
     plus a numeric priority via `self.patient_profile_drug_priority`.
   - Force `Form = "TAB"` for ramipril (same special-case rule).
5. **Pick the best historical Rx**:
   - Skip rows whose status priority is `-1` (means "ignore this row").
   - Filter to combination/non-combination drugs based on
     `is_combination_drug(asked_generic, asked_strength)`.
   - Filter rows whose Form is in the asked `InterchangableForms` (gives them score 1; else 0).
     Pick the highest-scoring forms.
   - Fuzzy-match the asked drug name against either `GenericName` or `BrandName` column
     (depending on which filter we used); if generic similarity is too low, retry with
     brand; if still too low, try generic-search-against-brand-column. Threshold for
     accepting any match is 0.7.
   - Among the survivors, pick rows with the **lowest `SPriority`** (i.e. the most
     "preferred" status).
   - If two or more survivors remain, fuzz-match strengths and keep the closest.
   - Take the first remaining row as `current_drug`.
6. **Apply the copy-over**: scroll down the in-Kroll list to the matching DIN's row index,
   press **Y** to confirm copy-over. Append a comment like
   `"Copied: (<Brand>,<Strength>); <Ago> Days Ago"` to `self.rx_comment`.
7. If no good match is found, the function still appends a clarifying comment
   (e.g. `"Didn't copy over, closest generic found (0.62): ..."`).
8. **Return to Drop Off**: presses F11; if Drop Off is detected, returns `(True, current_drug)`,
   otherwise `(False, {})` with `response_message` set.

### 2.6 `_find_words_positions(search_for, look_in_grids=None, right_node=0)`

- Takes a screenshot, runs `UIAnalysis.find_words_positions` to OCR-detect the listed
  phrases, optionally filters them to only certain grid regions on the screen.
- `right_node=1` also captures the text immediately to the right of the matched word
  (useful to read a value next to a label, e.g. the value next to `"Pack Size"`).
- Used in `_step5__select_rx` to detect the "refill/copy already exists" warning.

### 2.7 `_words_similarity(a, b, label)`

- Wrapper around a fuzzy-string similarity function (RapidFuzz). Returns a float between
  0 and 1. Used for doctor-name, strength, drug-name, status, and form matching.

### 2.8 `_step3__select_doctor()`

- Re-runs the doctor-selection step on the current Rx (used here only when the copied-over
  Rx had a doctor that doesn't resemble the one the patient is supposed to be using now).

### 2.9 `_select_rx(rx_data, existed_rx)`

The drug-selection / drug-search heart of the step. Returns `(ok, pack_size, drug_changed)`.

1. **Choose a `select_type`** from `rx_data["SelectBy"]`:
   - `"priority"` → priority (use top-priority generic equivalents),
   - `"brand"` → brand (force the brand entry),
   - `"generic"` → generic (just take the highest-stock generic),
   - else → `"regular"` (iterate priority groups by stock).
2. **Decide if the drug needs to be changed at all** by comparing the existing Rx's
   strength to the new Rx's strength:
   - Look up the existing DIN in the local DB (`pharmacy_drugs.get_by_din`).
   - Compute strength similarity. If `> 0.91`, mark `change_drug=False` (we keep the same
     drug — only usage will change).
   - Otherwise, append `"Dosage Changed;"` to the comment, and try to find a new drug in
     the DB matching `BrandName + new strength + form`
     (`pharmacy_drugs.search_by_drug`, similarity > 0.85). The result becomes `new_drug_db`.
3. **If `change_drug`**, call `_search_rx(rx_data, new_drug_db, select_type, substitution_allowed)`.
   That helper:
   - Builds the search string (DIN if `regular` and we have one, else `Name,Strength`).
   - Uses Ctrl+D, Ctrl+A, Backspace to clear the search box, then types the search and
     hits Enter.
   - Detects which screen we landed on:
     - `drop_off` / `drug_profile` → drug was selected directly, done.
     - `drug_search_list` → multiple matches; check `_check_records_availability`,
       optionally retry with active/inactive toggle (Ctrl+A, Enter), and fall back to
       searching by BrandName if the first attempt was generic and produced nothing.
   - When a list is shown, calls `get_table_grid()` + `UIAnalysis.extract_table_data("drug")`,
     then chooses a row via `_select_row_from_drug_list(...)` and presses Down N times +
     Enter.
   - Cleans up any popups (`drug_alert`, `drug_sub`) and presses F11 until back on Drop Off.
4. **Avoid the generic-equivalent popup** — defines and immediately calls a local
   `avoid_generic_equivalent_pop_up()` that OCR-searches for `"select an option"` /
   `"product is available"` and presses **C** to dismiss if found. Called once after
   `_search_rx` and again later.
5. **If the drug was changed AND substitution is allowed**, calls
   `_select_alternative_drug(select_type)` — this opens the Drug Formulary with **Alt+G**,
   parses the table of generic equivalents (scrolling and de-duping), and:
   - For `"brand"` mode: jumps to the bottom of the list and presses Enter.
   - For `"generic"` mode: picks the row with maximum On-Hand stock (ignoring priority).
   - For `"priority"` mode: picks max-On-Hand within the top priority group; falls back to
     first row if no stock.
   - For `"regular"` mode: walks each priority group in ascending order, picks the first
     group that has any stock; within it picks max-On-Hand, tie-broken by min Unit Cost.
   - It then arrows down to the chosen row and presses Enter (or Esc if nothing matched),
     and retries Esc until the Drug Formulary closes.
6. Calls `avoid_generic_equivalent_pop_up()` once more to be safe.
7. **If `rx_data["PackSize"]` is set**, calls `_get_drug_profile_data()` to capture the
   pack size of the finally-selected drug.

### 2.10 `_select_row_from_drug_list(table_data, new_rx, substitution_allowed, searched_with)`

Given the OCR'd drug-search results, picks the best row. Decisions:

1. For each row, normalize DIN (digits, zero-padded), DB-lookup via `pharmacy_drugs.get_by_din`,
   prefer the active record. If none, fall back to `search_by_generic` /`search_by_brand`,
   and remember the missing DINs.
2. Resolve form via `drug_forms.resolve_drug_form(rc_form).standard_form`. Force `TAB (Tablet)`
   for caplets. Decide whether each row is a combination drug via `is_combination_drug`.
3. Filter the table to rows whose combination-status matches the asked drug. If that
   filter produces nothing, fall back to all rows.
4. Normalize OnHand to numeric (commas stripped). Normalize HCl variants in names via
   `normalize_hcl`.
5. Pick weights and column for similarity:
   - Brand search (no substitution allowed): Name 50%, Strength 30%, Form 20% on `BrandName`.
   - Otherwise: Name 40%, Strength 40%, Form 20% on `GenericName`.
6. Compute three similarities per row (Name/Strength/Form) and a composite score.
   `form_key()` either uses the full lowered form, or just the leading letters, depending
   on `self.drug_filter_using_full_form`.
7. Take all rows whose composite score is within 0.03 of the maximum.
8. Among those top candidates, pick the one with the **highest On-Hand**.
9. Find that row's index in the original (unfiltered) `table_data` and return it.
10. If everything is empty, sets a `response_message` about missing DINs and returns 0.

### 2.11 `_check_records_availability(table_name)`

OCR-checks the screen for the literal `"no records found"` phrase. Loops up to
`self.default_retry` times until the screen is stable. Returns `True` if records are
present, `False` otherwise.

### 2.12 `_get_drug_profile_data()`

Opens the drug profile (Ctrl+D, Enter), confirms via `_get_current_screen(["drug_profile"])`,
dismisses `drug_alert` popups, then OCR-locates the `"pack size"` label in grid 3 and reads
the text in its right-node. Extracts the first numeric token (`re.search(r"[-+]?\d*\.?\d+", ...)`).
Presses **F11** to return to Drop Off. Returns `{"pack_size": <number>}`.

### 2.13 `_select_alternative_drug(search_method)` (Drug Formulary handling)

Press Alt+G to open the Drug Formulary. Loops up to `default_retry` times waiting for the
window title to be `"Drug Formulary"`. Inside it:

- For `brand`: bottom-of-list + Enter.
- For everything else: scrolls through the table 7 rows at a time, calling `get_table_grid()`
  and `UIAnalysis.extract_table_data("generic_equivalent")` repeatedly. Stops when:
  - The current screenshot is ≥99% identical (lower half) to the previous one, OR
  - A page returned fewer than 8 records.
- Returns to top using `top_of_list(len(unique_records) + 2)`.
- Builds a DataFrame, deduplicates rows, normalizes `Pri` / `On Hand` / `Unit Cost`, then
  fills missing `Pri` values: leading NaNs back-filled, middle NaNs forward-filled, trailing
  NaNs marked as `max_pri + 1` (unassigned).
- Picks a record using `select_best_record` (rows with stock, sorted by On Hand desc, Unit
  Cost asc) per the priority rules described in §2.9 step 5.
- Finds the row index by matching DIN+Drug+Manufacturer+Unit Cost, scrolls down to it, presses
  Enter. If nothing matched, presses Esc.
- After the selection, retries Esc until the Drug Formulary window is closed.

### 2.14 `_handle_pop_up_windows(only=...)`

Generic helper that closes Kroll popups by name (e.g. `rx_dropoff_form`, `drug_alert`,
`drug_sub`, `retrieve_all`, `patient_alert`). It returns `(is_pop_up, info)`. Used at
several points to clear blocking dialogs.

### 2.15 `_rx_usage_update(rx_data, pack_size, existed_rx, drug_changed)`

The post-selection part: writes SIG, quantities, refills, days, status, date, and comment.

1. **Compute dispense Qty**: Start from `rx_data["Quantity"]`. If `PackSize` is requested
   and `pack_size > 0`, round up the qty to a whole number of packs:
   `ceil(qty / pack_size) * pack_size`.
2. **Compute Auth Qty**: `(refills + 1) * qty` if not given, or always when `PackSize` is on.
3. **Default Days** to 30.
4. **Read current usage** via `_get_current_usage_data(drug_changed)` — for unchanged
   drugs, copies the existing SIG/qty/days from Kroll (Ctrl+D, Tab + Copy from clipboard).
5. **Nursing-home adjustment**: For non-PackSize Rxs in a nursing home:
   - Append `"Bubble Pack."` (or `"Review Bubble Pack."` when current days are missing) to
     `rx_comment`.
   - If days are missing, default them to the number of days in the current month
     (`calendar.monthrange`).
   - Cap dispense qty at `bubble_pack_days * dosage` and days at `bubble_pack_days`.
6. **Decide whether the SIG needs to be retyped (`change_sig`)**:
   - Compare current daily dose (`curr_qty / curr_days`) against new (`qty / days`) and
     auth (`auth_qty / days`) daily doses. If either matches, `change_sig=False`.
   - Otherwise, if days are unchanged AND form is liquid-ish (not tablet/caplet/capsule)
     AND `check_qty_change_needed` is on, keep current qty.
   - If qty and days both end up unchanged, `change_sig=False`.
7. **Type SIG**:
   - If changing, Ctrl+D, Tab, Ctrl+A, type the SIG. For ages ≤ 14, replace `"TAKE"` with
     `"GIVE"`.
   - If not changing, just Ctrl+D, Tab, and append `"Review SIG.;"`.
   - Confirms we're still on Drop Off after typing.
8. **Type Qty / Auth Qty / Refills / Days**:
   - Click `disp_qty` (or Tab if not configured), Ctrl+A, write qty, Tab.
   - If `auth_qty` element is configured, click it, write `auth_qty`. Otherwise Tab to
     refills field, write refills.
   - Tab to days, Ctrl+A, write days.
9. **Rx-Status**:
   - From `rx_data["Rx-Status"]` (default `"auto"`).
   - In `auto` mode: default to `"fill"`; if `existed_rx["Due"]` exists and is not a date
     (no `-`), use `"unfill"` instead.
   - Tab twice and press the keys for each character of the status string
     (e.g. `f`, `i`, `l`, `l`).
10. **Rx-Date**:
    - If `self.fill_rx_date` is on, parses `pr_data["Rx-Date"]` (day-first); falls back to
      today on failure. Types the date as `ddmmyyyy` (slashes removed) and Tabs.
    - Otherwise, Tab twice to skip.
11. **Comment**:
    - Pushes `"<DrugName>: <rx_comment minus 'AI-Filled;'>"` onto `self.status_response`.
    - Filters `rx_comment` to drop any segment that mentions `DIN` (regex).
    - Writes the filtered comment into the field.
    - Resets `self.rx_comment = "AI;"` for the next Rx.
12. Sleeps for `self.wait_for["finalize_rx"]` and returns `True`.

### 2.16 `_get_current_usage_data(drug_changed)`

If the drug was unchanged (i.e. we kept the copied-over drug):

- Ctrl+D to focus the drug field, Tab to the SIG, Copy → reads SIG from the clipboard.
- Click `disp_qty` (or Tab), Copy → reads current dispense qty.
- Tab twice to days, Copy → reads current days.
- Returns `{"sig": str, "qty": float, "days": int}`.

If the drug *was* changed, returns zeros — we don't trust the previous SIG/qty/days.

### 2.17 `ui_action.*` primitives used here

These are one-line wrappers over PyAutoGUI; for completeness:

- `ctrl_hotkey(k)`, `alt_hotkey(k)`, `shift_hotkey(k)` — modifier+key combos.
- `action(key)` / `action(["down", "down"])` — single key or a sequence of keys.
- `write_text(text=..., interval=..., action=...)` — types a string and optionally presses
  a finishing key (e.g. Enter).
- `click_at(x, y)` — left-click at screen coords.
- `screenshot()` / `get_table_grid()` — captures the screen / the data-grid region.
- `top_of_list(n)` / `bottom_of_list()` — scroll/jump helpers in lists.
- `copy()` — Ctrl+C.
- `sleep(seconds)` — wait a configurable amount.

### 2.18 External services touched

- `pharmacy_drugs.get_by_din(pharmacy_id, din)` — DB lookup by DIN.
- `pharmacy_drugs.search_by_drug / search_by_generic / search_by_brand` — fuzzy DB lookups.
- `drug_forms.resolve_drug_form(form_str)` — canonical form resolver
  (e.g. `"caplet"` → `"TAB (Tablet)"`).
- `UIAnalysis(screenshot)` — OCR + table extraction service used in several places:
  `find_words_positions`, `extract_table_data("drug" | "patient_drug" | "generic_equivalent")`.

---

## 3. Decision flow at a glance

```
Drop Off?  ── no ─▶  abort with friendly message
   │ yes
   ▼
"Don't Add" button visible?  ── yes ─▶  click it (clear current drug)
   │
   ▼
_select_existed_rx
   │   open patient profile (F3)
   │   filter by generic, then brand if empty
   │   build candidate table (DB-backed, dedup by DIN)
   │   filter by combination-drug type
   │   filter by interchangeable form
   │   fuzzy-match name (generic → brand → generic-vs-brand)
   │   pick lowest-SPriority group, then closest strength
   │   press Y to copy-over (or skip, with comment)
   │   F11 back to Drop Off
   ▼
"refill/copy already exists" on screen?  ── yes ─▶  Space + abort
   │
   ▼
existed_rx doctor matches requested doctor?  ── no ─▶  _step3__select_doctor()
   │
   ▼
_select_rx
   │   strength similar to existed?  ── yes ─▶  keep drug
   │                                    no ─▶  search DB for new DIN
   │   _search_rx (Ctrl+D, type, Enter)
   │       direct hit?  pick & done
   │       list?        score Name/Strength/Form, max OnHand
   │       no records?  retry with Brand, retry with active/inactive
   │   avoid_generic_equivalent_pop_up
   │   if substitution allowed AND drug changed:
   │       _select_alternative_drug (Alt+G, Drug Formulary)
   │           brand:    bottom + Enter
   │           generic:  max OnHand
   │           priority: top-priority group, max OnHand (fallback first)
   │           regular:  iterate priorities, first with stock
   │   if PackSize requested: read pack size from Drug Profile
   ▼
_rx_usage_update
   │   compute qty (round up to packs if needed)
   │   compute auth qty
   │   nursing-home adjustments
   │   compare daily doses → decide change_sig
   │   type SIG (or skip, mark "Review SIG")
   │   type qty / auth qty / refills / days
   │   set Rx status (fill / unfill from Due)
   │   optional Rx date
   │   write filtered comment, reset rx_comment
   ▼
Ctrl+D, Ctrl+S, sleep
   │
   ▼
rx_dropoff_form popup?  ── yes ─▶  abort with "already exists"
   │ no
   ▼
return True
```

---

## 4. Failure modes (when `_step5__select_rx` returns `False`)

- Not on Drop Off when entered, or not back on Drop Off after a sub-action.
- `_select_existed_rx` failed (table couldn't be parsed, or missing DINs in DB).
- "A refill/copy to new todo item already exists for this rx" detected (before save).
- `_select_rx` failed (no drug found, drug-search list table couldn't be parsed,
  drop-off screen lost).
- `_rx_usage_update` failed (Drop Off lost while typing SIG).
- A `rx_dropoff_form` popup appeared after Ctrl+S (interpreted as duplicate Rx).

In every failure path, `self.response_message` is set so the user gets a clear,
actionable error.
