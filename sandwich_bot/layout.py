"""The plot's layout and the standard camera, measured live (2026-12-10).

Everything that depends on where the camera points is calibrated for one
*standard view*, which the bot restores itself (Game.normalize_camera):

* zoom: held all the way in with I -- the game stops it at a fixed distance,
  which is also where a fresh join starts;
* tilt: the 'Collect' label over the plate at ``COLLECT_Y`` of the screen
  height when standing at the lever (a fresh join's default);
* yaw: squared on the plate from the lever (Game.align_camera).

Routes start at the lever (Home). Its spot is walled in at both sides, so a
sideways step always stops at the same place; from there a short walk forward
reaches a *hub* beside the sandwich, from where one whole row of machines faces
the camera: the toasters from the left hub, the pans from the right one.
"""
from __future__ import annotations

# ---------------------------------------------------------------- standard view
COLLECT_Y = 0.345            # Collect label y at Home (fresh join: 0.341-0.348)
COLLECT_Y_TOL = 0.015
COLLECT_H_MIN = 0.020        # label text height below this: zoomed out (standard 0.022-0.026)
PITCH_PER_PT = 0.0007        # label y change per point of vertical right-drag (dy > 0 moves it up)
DRAG_AT = (0.70, 0.62)       # drags start here: open 3D view, clear of the chat window and prompts
ZOOM_IN_S = 0.6              # holding I this long always reaches the game's zoom limit
ALIGN_TOL = 0.04             # arrow keys: one tap turns 2-4 degrees, so no finer than this
YAW_FINE_TOL = 0.008         # routes: then squared to well under a degree with small mouse drags
TURN_DEG_PER_S = 133.0       # arrow-key camera turn rate (a full circle in 2.7 s, measured upstairs)

# ----------------------------------------------------------------------- hubs
# key holds from the lever (camera squared on the plate). The sideways step ends
# against the lever spot's wall (0.5 s and 1.0 s land on the same place).
# (the sideways 0.6 s steps end against a wall; the others were measured with key
# holds that ran ~0.05 s long, before ``inputs.precise_sleep``, hence the 0.05s)
HUB_ROUTE = {
    "toaster": (("a", 0.6), ("w", 1.05)),
    # one step further right: from beside the plate the sandwich's flag hides pan 2
    "pan": (("d", 0.6), ("w", 1.05), ("d", 0.45)),
}
HOLD_OVERRUN_S = 0.05        # routes stored before ``precise_sleep``: their walks ran this much longer
MACHINE_SIDE = {"toaster": "left", "pan": "right"}

# camera turn at the hub before reading the row: a right-drag of this many points
# (> 0 = right; ~0.1 degree a point)
HUB_VIEW_DRAG = {"toaster": 0, "pan": 200}
TURN_PTS_PER_X = 1200.0      # drag points that move a machine's screen across the view (measured ~1100-1300)
# where the row's screens sit in the hub view (normalised x, machine 0 first);
# None: not measured yet -- learned from the first view that shows the whole row
ROW_EXPECTED: dict[str, list[float] | None] = {
    # measured 2026-12-10 (three reads of the left hub agreed within 0.01)
    "toaster": [0.078, 0.246, 0.365, 0.464, 0.558],
    # right hub, turned right 200 points: five INSERT FOOD
    "pan": [0.224, 0.354, 0.473, 0.603, 0.788],
}
# their text heights in that view (fraction of the screen height): the row's
# nearest machine has much the biggest screen, which pins down which is which
ROW_HEIGHTS: dict[str, list[float]] = {
    "toaster": [0.076, 0.041, 0.027, 0.019, 0.018],
    "pan": [0.020, 0.016, 0.019, 0.028, 0.052],
}
ROW_ROI = (0.0, 0.15, 0.885, 0.65)   # the screens' band in a hub view (paid buttons excluded)
ROW_MIN_H = 0.010                    # shorter text is a far-away plot's screen

# Upstairs, the floor button lands the character on one spot, facing the same way
# every time (the camera's yaw carries over: squared at Home, the view on arrival
# was the same on every trip, 2026-12-11). That spot is the boards' hub. From
# there the five boards stand round a curved counter: board 1 far to the left,
# board 3 just ahead, board 5 far to the right (about 85 degrees to each side; a
# full turn of the camera is ~4600 drag points). The sandwich and its hole are
# behind the spot. Their screens are read in three views: (drag from the arrival
# yaw, where each board's screen sits in that view, board 0 first).
BOARD_VIEWS = (
    (0, {2: 0.498}),
    (-700, {0: 0.209, 1: 0.536}),
    (700, {3: 0.461, 4: 0.789}),
)
# The knife sweeps over a board's screen as it cuts and hides or changes the
# leading digit for seconds at a time (live, 15 looks in 4 s: '3:18' eleven times,
# the true '8:18' four times in a row; '0:40' for 10:40). So a board's timer counts
# when BOARD_READS looks at least BOARD_READ_SPAN s apart agree, or, when the looks
# differ but agree on the seconds (the knife never hides those), as the longest and
# then largest reading. At most BOARD_LOOKS looks, BOARD_LOOK_GAP s apart.
BOARD_READS = 3
BOARD_READ_SPAN = 0.8
BOARD_LOOKS = 6
BOARD_LOOK_GAP = 0.25
# A board's screen is also a progress bar (``V.board_fill``; live, within ~2.5 % of
# elapsed / 105 min). A timer read off by more than this share of the cook time is
# the knife's doing; with the bar read, two looks that agree settle a board.
BAR_TOL = 0.04

# routes from the hub: turn to face the machine, then walk straight at it
WALK_MAX_S = 3.5                     # learning: give up when no prompt shows by then
# A machine's prompt shows only close up, and a toaster approached at a slant then
# slides the character along its face to the next one (live, toaster 3: its prompt
# from ~1.0 to ~1.6 s of walking, then toaster 4's). Learning steps through that
# stretch, looking at rest after each step, and keeps its middle.
LEARN_STEP_S = 0.1                   # learning: W held per step once a prompt shows
LEARN_LOOKS = 14                     # ... looks at rest, at most
# A prompt floats over its own machine; seen from where the bot walks up, that
# machine's screen is the first one right of the prompt's E key: toasters
# +0.05..0.10 of the width (screen on the front), pans +0.04..0.19 (screen on the
# counter behind the pan); a neighbour's screen further right is +0.35 or more
# (measured live at the ends of walks, 2026-12-11).
PROMPT_SCREEN_LEFT = 0.03
PROMPT_SCREEN_RIGHT = 0.25
# A board's screen stands up behind the board, high above its prompt, and walked up
# to from the upstairs hub it is on either side of the E key: boards 4 and 5 have it
# 0.10-0.23 of the width to the left and 0.25-0.50 of the height up (live,
# 2026-12-11, as the prompt sinks while the character closes in). The next board's
# screen is far off to the side, so a board's is the nearest one within these.
BOARD_SCREEN_DX = 0.25
BOARD_SCREEN_DY = 0.6
# A CLICK sign out of view after a route's walk is looked for by tracked drags this
# far from where the walk ended, in this order: right round to behind, then the left
# side (a full turn is ~4600 points, the view ~1500 wide, so these cover the circle).
# Live, toaster 5's was out of view every time, and further than 900 points either
# side (2026-12-12: looks at +-450 and +-900 missed it); the arrow-key sweep found it
# turning right for 9-11 steps (14-18 s) and lost the tracked yaw. A route remembers
# the turn that centred its sign (``face``) when at least FACE_MIN_PTS.
SIGN_LOOK_PTS = (600, 1200, 1800, 2300, -600, -1200, -1800)
FACE_MIN_PTS = 150
# ... and the screen of the machine the character stands at is often hidden behind
# the character, in the middle of the view: a prompt with no screen by it whose
# E key + PROMPT_SCREEN_DX is within HIDDEN_BAND of the middle has its screen there
PROMPT_SCREEN_DX = 0.07
HIDDEN_BAND = 0.12
LEARN_TIMER_TOL = 20.0               # learning: k's screen shows the timer just read from the hub, +-
LEARN_AIM = 0.4                      # learning: walk this far into k's stretch (0 = its start)
LEARN_MARGIN_S = 0.06                # learning: a replay this much longer must end at k's too (else shortened by half)
BOARD_BELOW_SIGN = 0.15              # by sight upstairs: a free board lies about this far (of the height) below its sign
LEARN_TRIES = 4                      # learning: failed tries (10, 20, 40 min apart) before a machine is left to sight
AHEAD_ROI = (0.0, 0.11, 0.885, 0.85)  # machine screens near the character (paid buttons excluded)
CENTER_TOL = 0.025                   # machine screen this close to the middle counts as faced
SIGN_CENTRE_TOL = 0.2                # starting: a CLICK sign this close to the middle needs no turn

# Tilt reset without seeing anything: the game stops the camera at a fixed angle
# when it looks up (its pitch is clamped), so a long drag up lands at the same tilt
# from anywhere, and the standard tilt is a fixed drag down from there. Measured
# live (tools/probe_tilt_sweep.py): the whole pitch range is ~2100 pt; the 'Pull
# Lever' prompt shows from ~600 pt down and moves 0.000214 screen heights per pt;
# the standard view (Collect label at COLLECT_Y) is ~1282 pt down from the top.
TILT_TOP_PTS = -3000          # more than the whole pitch range: always reaches the clamp
TILT_FROM_TOP_DEFAULT = 1282  # until learned (learned["tilt_from_top_pts"])
# the lever's prompt as the tilt reference at Home when food on the pedestal hides
# the Collect label (fixtures: y 0.537-0.543 in the standard view)
PROMPT_Y = 0.540
# the plate hidden by food in hand: the lever prompt's x at Home in the standard
# view (squared; learned as learned["prompt_x_square"]) and how much further the
# plate moves than the prompt when the camera turns (fixtures: 2.8-3.6)
PROMPT_X_SQUARE = 0.470
PLATE_PER_PROMPT_X = 3.3
PROMPT_Y_TOL = 0.005
PROMPT_PER_PT = 0.000214
