"""UI analysis API."""
import os
import time
import yaml
import numpy as np
import pandas as pd

from rapidfuzz import process, fuzz
from typing import override

from .microservices import paddleocr_v3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WHICH_SCREEN_CONFIG = os.path.join(BASE_DIR, "configs", "which_screen_checks.yml")

with open(WHICH_SCREEN_CONFIG) as yml_file:
    SCREEN_CHECKS = yaml.safe_load(yml_file)


class UIAnalysis:
    @override
    def __init__(self, image, logger=None) -> None:
        self.image = image
        self.logging = logger

    def _get_ocr_df(self):
        response = paddleocr_v3.ocr_from_image(self.image)
        response_items = response.get("items", [])
        if response_items:
            response_item = response_items[0]
            response_status = response_item.get("status", "failed")
            if response_status == "ok":
                response_data = response_item.get("ocr_pos")
                ocr_df = pd.DataFrame.from_dict(response_data, orient="index").reset_index(drop=True)

                ocr_df = ocr_df.sort_values(by=["l_num", "w_num"]).reset_index(drop=True)
                ocr_df["c"] = list(zip(((ocr_df["x"] + ocr_df["xx"]) // 2).astype(int),
                                       ((ocr_df["y"] + ocr_df["yy"]) // 2).astype(int)))
                ocr_df["txt"] = ocr_df["txt"].astype(str).str.lower()

                ocr_grid_df = self._apply_grid_position(ocr_df.copy())
                return ocr_grid_df

        return pd.DataFrame()

    def _apply_grid_position(self, pos_data):
        # Vectorized assignment of grid positions based on image quadrants
        coords = np.array(pos_data["c"].tolist())
        if coords.size == 0:
            pos_data["grid_pos"] = -1

        cx = coords[:, 0]
        cy = coords[:, 1]
        w, h = self.image.size
        x_mid = w // 2
        y_mid = h // 2

        grid_pos = np.full(cx.shape, -1, dtype=int)
        grid_pos[(cx >= 0) & (cx <= x_mid) & (cy >= 0) & (cy <= y_mid)] = 1
        grid_pos[(cx > x_mid) & (cx <= w) & (cy >= 0) & (cy <= y_mid)] = 2
        grid_pos[(cx >= 0) & (cx <= x_mid) & (cy > y_mid) & (cy <= h)] = 3
        grid_pos[(cx > x_mid) & (cx <= w) & (cy > y_mid) & (cy <= h)] = 4
        pos_data["grid_pos"] = grid_pos

        return pos_data

    def find_words_positions(self, search_words, include_right):

        st_time = time.time()

        display_ocr = self._get_ocr_df()
        words_positions = [
            self._find_word_positions_operations(display_ocr, word, include_right) for word in search_words
        ]
        response = {
            "words_positions": words_positions
        }

        et_time = format(time.time() - st_time, ".2f")
        self.logging.info(f"find_words_positions ({et_time} sec): {response}")

        return response

    def _find_word_positions_operations(self, pos_data, word, include_right=False):
        words_finding_threshold = 0.8
        pos_df = pos_data  # local alias to avoid repeated attribute lookups

        # Same finder as before
        pos_findings = self._similar_from_df(pos_df, word, column="txt", threshold=words_finding_threshold)

        # If nothing found, return identical shape
        if not pos_findings:
            return {"word": word, "positions": []}

        # Batch-fetch all matched rows at once
        idxs = [int(rc["index"]) for rc in pos_findings]
        rows = pos_df.loc[idxs, ["c", "x", "y", "xx", "yy", "txt", "grid_pos", "sd_ix"]]

        # Preload right-node rows for all sd_ix != -1 in one go
        right_map = {}
        if include_right:
            sd_ix_vals = [int(v) for v in rows["sd_ix"].tolist() if int(v) != -1]
            if sd_ix_vals:
                r_rows = pos_df.loc[sd_ix_vals, ["c", "txt"]]
                # Build map: sd_ix -> {position, text}
                right_map = {
                    int(idx): {"position": [row["c"][0], row["c"][1]], "text": row["txt"]}
                    for idx, row in r_rows.iterrows()
                }

        # Build the output, preserving score formatting and structure
        positions = []
        # zip in original order so scores line up with rows
        for (_, row), rc in zip(rows.iterrows(), pos_findings):
            c0, c1 = row["c"][0], row["c"][1]
            word_details = {
                "pos_details": {
                    "position": [c0, c1],
                    "coordinate": [row["x"], row["y"], row["xx"], row["yy"]],
                    "text": row["txt"],
                    "grid": row["grid_pos"],
                },
                "score": rc["score"],  # keep as original (string like "0.82")
            }

            if include_right:
                sd_ix = int(row["sd_ix"])
                word_details["right_node"] = right_map.get(sd_ix, {"position": [], "text": ""})

            positions.append(word_details)

        return {"word": word, "positions": positions}

    def on_which_screen(self):
        st_time = time.time()

        display_ocr = self._get_ocr_df()
        screen_name = self._on_which_screen_operation(display_ocr)

        et_time = format(time.time() - st_time, ".2f")
        self.logging.info(f"on_which_screen ({et_time} sec): {screen_name}")

        return screen_name

    def _on_which_screen_operation(self, pos_data):
        which_screen_list = SCREEN_CHECKS
        current_screen = None
        best_confidence = 0.0
        words_finding_threshold = 0.8

        # Pre-group once for fast lookup.
        grouped = {int(g): grp for g, grp in pos_data.groupby("grid_pos")}

        # Cache to avoid recomputing the same (grid, word) check across screens.
        # Value: bool -> whether this word is found in this grid at threshold.
        found_cache = {}

        for screen, grid_checks in which_screen_list.items():
            # Normalize grid keys to int once.
            grid_checks_int = {int(k): v for k, v in grid_checks.items()}

            total_checks = len(grid_checks_int)
            if total_checks == 0:
                # No checks means confidence 0 for this screen.
                continue

            true_checks = 0
            processed = 0

            for grid_val, words in grid_checks_int.items():
                processed += 1
                grid_data = grouped.get(grid_val)
                if grid_data is None or grid_data.empty:
                    # No data in this grid -> can't satisfy this check.
                    # Prune if even perfect remaining can't beat best.
                    remaining = total_checks - processed
                    achievable = (true_checks + remaining) / total_checks
                    if achievable <= best_confidence:
                        break
                    continue

                # Try words until one matches (same functionality as before).
                matched = False
                for word in words:
                    key = (grid_val, word)
                    found = found_cache.get(key)
                    if found is None:
                        matches = self._similar_from_df(
                            grid_data, word, column="txt", threshold=words_finding_threshold
                        )
                        found = bool(matches)
                        found_cache[key] = found
                    if found:
                        matched = True
                        true_checks += 1
                        break  # only one match per grid counted

                # If we've already satisfied all grids, we can exit early.
                if true_checks == total_checks:
                    break

                # Prune: if even perfect remaining can't exceed current best, stop.
                remaining = total_checks - processed
                achievable = (true_checks + remaining) / total_checks
                if achievable <= best_confidence:
                    break

            confidence = true_checks / total_checks
            if confidence > best_confidence:
                best_confidence = confidence
                current_screen = screen

                # If we've hit perfect confidence for this screen, no need to check others.
                if best_confidence == 1.0:
                    break

        return current_screen if best_confidence > 0.5 else "unknown"

    @staticmethod
    def _similar_from_df(df, word, column="txt", threshold=0.7):
        # Ensure a string array (handles NaN/None gracefully)
        vals = df[column].astype(str).values

        # Compute similarity for all rows at once; cdist returns a (N, 1) array
        # Using fuzz.ratio and normalizing to 0..1 just like before
        scores = process.cdist(vals, [word], scorer=fuzz.ratio, dtype=np.float32).ravel() / 100.0

        # Threshold mask
        mask = scores >= threshold

        # Build results with the same structure (score formatted to 2 decimals as string)
        idxs = df.index.to_numpy()[mask]
        sel_scores = scores[mask]
        results = [{'index': int(i), 'score': format(float(s), ".2f")} for i, s in zip(idxs, sel_scores)]

        # Keep the existing sorting behavior (descending by the stringified score)
        results.sort(key=lambda x: x['score'], reverse=True)
        return results

    def extract_table_data(self, table_of):
        st_time = time.time()

        table_status = "failed"
        table_message = ""
        table_records = {}
        records_df = pd.DataFrame()

        response = paddleocr_v3.tables_from_image(self.image, table_of=table_of)
        response_items = response.get("items", [])
        if response_items:
            response_item = response_items[0]
            response_status = response_item.get("status", "failed")
            if response_status == "ok":
                table_result = response_item.get("table_result")
                table_status = table_result.get("status")
                table_message = table_result.get("message")

                table_data = table_result.get("data", {})
                table_records = table_data.get("table_data", {})
                # table_coors = table_data.get("table_cells", {})

                records_df = pd.DataFrame.from_dict(table_records, orient="index").reset_index(drop=True)
                # coors_df = pd.DataFrame.from_dict(table_coors, orient="index").reset_index(drop=True)

        et_time = format(time.time() - st_time, ".2f")
        if records_df.empty:
            self.logging.info(f"extract_table_data ({et_time} sec) api response: {response}")
        else:
            self.logging.info(f"extract_table_data status : \n{table_status}")
            self.logging.info(f"extract_table_data message: \n{table_message}")
            self.logging.info(f"extract_table_data ({et_time} sec): \n{records_df.to_markdown()}")

        return table_status, table_message, table_records, records_df


__all__ = [
    "UIAnalysis",
]
