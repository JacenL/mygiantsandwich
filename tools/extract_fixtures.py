"""Extract named still frames from the screen recordings in data/ into tests/fixtures/.

The recordings and fixtures are git-ignored (large). Re-run this script any time:
    .venv/bin/python tools/extract_fixtures.py
"""
from __future__ import annotations

import glob
import os
import shutil
import sys

import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
OUT = os.path.join(ROOT, "tests", "fixtures")

# name -> (substring of recording filename, seconds)
FRAMES: dict[str, tuple[str, float]] = {
    # --- Classic-camera full trips -------------------------------------------------
    "rasp_home_label_zucchini": ("raspberry full", 0.5),
    "rasp_home_label_potato": ("raspberry full", 4.0),
    "rasp_home_label_sourdough": ("raspberry full", 5.5),
    "rasp_home_label_mushroom_secret": ("raspberry full", 9.0),
    "rasp_home_label_raspberry": ("raspberry full", 11.0),
    "rasp_buy_prompt": ("raspberry full", 11.5),
    "rasp_holding_walk": ("raspberry full", 13.0),
    "rasp_pans_highlight": ("raspberry full", 13.5),
    "rasp_insert_prompt": ("raspberry full", 14.0),
    "rasp_click_knob": ("raspberry full", 14.5),
    "rasp_knob_hover": ("raspberry full", 15.0),
    "rasp_started_finish_food": ("raspberry full", 16.0),
    "rasp_back_home": ("raspberry full", 20.5),
    "strudel_home_label": ("toaster strudel full", 0.5),
    "strudel_buy_prompt": ("toaster strudel full", 2.5),
    "strudel_toasters_highlight": ("toaster strudel full", 4.5),
    "strudel_insert_prompt": ("toaster strudel full", 5.5),
    "strudel_click_lever": ("toaster strudel full", 6.0),
    "strudel_lever_hover": ("toaster strudel full", 6.5),
    "strudel_started": ("toaster strudel full", 7.0),
    "strudel_back_home": ("toaster strudel full", 9.0),
    # --- safety / recovery ---------------------------------------------------------
    "finish_food_prompt": ("cancel finish food payment", 0.5),
    "robux_window": ("cancel finish food payment", 3.0),
    "robux_window_closed": ("cancel finish food payment", 7.5),
    "disconnected": ("disconnect to reconnect", 1.0),
    "reconnect_loading": ("disconnect to reconnect", 4.5),
    "reconnected_mic_toast": ("disconnect to reconnect", 6.0),
    "reconnected_home": ("disconnect to reconnect", 9.5),
    "join_app_home": ("joining into private server", 0.0),
    "join_server_list": ("joining into private server", 9.0),
    "join_loading": ("joining into private server", 12.5),
    "join_in_game": ("joining into private server", 15.0),
    # --- finishing / collecting ----------------------------------------------------
    "finish_timer_0_02": ("toaster strudel finishing", 4.0),
    "finish_timer_0_01": ("toaster strudel finishing", 5.0),
    "finish_insert_again": ("toaster strudel finishing", 6.5),
    "collect_before": ("collecting money", 1.0),
    "collect_on_pedestal": ("collecting money", 3.0),
    "collect_on_pad": ("collecting money", 7.0),
    # --- pans / floors -------------------------------------------------------------
    "ground_pan_00": ("bottom floor pan", 0.0),
    "ground_pan_05": ("bottom floor pan", 5.0),
    "ground_pan_10": ("bottom floor pan", 10.0),
    "ground_pan_15": ("bottom floor pan", 15.0),
    "ground_pan_21": ("bottom floor pan", 21.0),
    "top_pan_01": ("top floor pan", 1.0),
    "top_pan_04": ("top floor pan", 4.0),
    "top_pan_08": ("top floor pan", 8.0),
    "top_pan_14": ("top floor pan", 14.0),
    "top_arrival": ("home and up", 2.0),
    "after_home_1": ("home and up", 8.0),
    "after_home_2": ("home and up", 12.5),
    "down_button_landing": ("home and up", 7.0),
    # --- older (Default camera) recordings: kiwi delivery + highlights --------------
    "kiwi_label": ("kiwi in the cutting board", 34.0),
    "kiwi_holding_top": ("kiwi in the cutting board", 38.0),
    "kiwi_board_highlight": ("kiwi in the cutting board", 40.0),
    "kiwi_insert_prompt": ("kiwi in the cutting board", 41.0),
    "kiwi_click_knife": ("kiwi in the cutting board", 41.5),
    "kiwi_knife_hover": ("kiwi in the cutting board", 42.5),
    "kiwi_started": ("kiwi in the cutting board", 44.0),
    "old_rasp_pull_silhouette": ("raspberry into the pan", 0.75),
    "old_rasp_pans_highlight": ("raspberry into the pan", 14.5),
    "old_rasp_knob_hover": ("raspberry into the pan", 15.0),
    "old_strudel_toasters_highlight": ("toaster strudel in the toaster", 96.5),
    "old_strudel_insert": ("toaster strudel in the toaster", 97.5),
    "old_strudel_lever_hover": ("toaster strudel in the toaster", 98.0),
}


def find_video(sub: str) -> str:
    hits = [f for f in glob.glob(os.path.join(DATA, "*.mov")) if sub in os.path.basename(f)]
    if len(hits) != 1:
        raise SystemExit(f"recording matching {sub!r}: found {len(hits)}")
    return hits[0]


def main() -> None:
    if not os.path.isdir(DATA):
        sys.exit("data/ folder not found")
    os.makedirs(OUT, exist_ok=True)
    caps: dict[str, cv2.VideoCapture] = {}
    for name, (sub, sec) in FRAMES.items():
        path = find_video(sub)
        cap = caps.setdefault(path, cv2.VideoCapture(path))
        cap.set(cv2.CAP_PROP_POS_MSEC, sec * 1000.0)
        ok, frame = cap.read()
        if not ok:
            print(f"!! could not read {name} @ {sec}s")
            continue
        cv2.imwrite(os.path.join(OUT, f"{name}.png"), frame)
        print(f"{name:34s} {frame.shape[1]}x{frame.shape[0]}  <- {os.path.basename(path)} @ {sec}s")
    # copy the still screenshots too (names normalised)
    for png in glob.glob(os.path.join(DATA, "*.png")):
        dst = "shot_" + os.path.basename(png).replace(" ", "_")
        shutil.copyfile(png, os.path.join(OUT, dst))
        print(f"{dst:34s} (screenshot)")


if __name__ == "__main__":
    main()
