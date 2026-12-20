"""Draw docs/images/findings.png for the README from build outputs.

Usage: python scripts/make_readme_figure.py   (after scripts/bootstrap.py; needs `pip install matplotlib`)
"""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
INK, MUTED, GRID = "#191919", "#666666", "#E6E6E6"
BLUE, NEUTRAL, WINDOW = "#257DE0", "#B9C3CF", "#F3F4F6"
POLICY_START = pd.Timestamp("2025-01-05")


def style(ax):
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#BDBDBD")
    ax.tick_params(colors=MUTED, labelsize=10)


def long_waits(ax, zones, overall_wait):
    top = zones.sort_values("mean_wait", ascending=False).head(6).iloc[::-1]
    colours = [BLUE if name == "JFK Airport" else NEUTRAL for name in top.zone_name]
    ax.barh(top.zone_name, top.mean_wait, height=0.56, color=colours)
    for y, (wait, trips) in enumerate(zip(top.mean_wait, top.trips)):
        ax.text(wait + 0.12, y, f"{wait:.1f} min  ·  {trips:,} trips", va="center", fontsize=10, color=INK)
    ax.axvline(overall_wait, color=MUTED, linestyle=(0, (4, 3)), linewidth=1.2)
    ax.text(
        overall_wait + 0.12,
        5.55,
        f"All Uber trips: {overall_wait:.2f} min",
        va="center",
        fontsize=9,
        color=MUTED,
        bbox={"facecolor": "white", "edgecolor": "none", "pad": 1},
    )
    ax.set_xlim(0, 11.5)
    ax.set_ylim(-0.6, 5.8)
    ax.set_xlabel("Mean pickup wait (minutes)", color=MUTED, fontsize=10)
    ax.tick_params(axis="y", length=0, labelsize=10, labelcolor=INK)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    style(ax)
    ax.set_title(
        "JFK combines a long wait with a large sample",
        loc="left",
        fontsize=12.5,
        fontweight="bold",
        color=INK,
        pad=24,
    )
    ax.text(
        0,
        1.03,
        "Longest mean waits by pickup zone, Uber (zones with ≥100 valid waits)",
        transform=ax.transAxes,
        fontsize=9.5,
        color=MUTED,
    )


def daily_trips(ax, daily):
    uber = daily[daily.provider_name == "Uber"].copy()
    uber["calendar_date"] = pd.to_datetime(uber.calendar_date)
    before = uber[(uber.calendar_date >= "2024-12-15") & (uber.calendar_date < POLICY_START)]
    after = uber[(uber.calendar_date >= POLICY_START) & (uber.calendar_date <= "2025-01-25")]
    for window in (before, after):
        start, end = window.calendar_date.min(), window.calendar_date.max() + pd.Timedelta(days=1)
        ax.axvspan(start, end, color=WINDOW, zorder=0)
        mean = window.trips.mean()
        ax.hlines(mean, start, end, color=INK, linewidth=1.2, zorder=2)
        ax.text(
            start + (end - start) / 2,
            3050,
            f"21-day avg {mean:,.0f}/day",
            ha="center",
            va="bottom",
            fontsize=9.5,
            color=INK,
            zorder=3,
        )
    ax.plot(uber.calendar_date, uber.trips, color=BLUE, linewidth=2, zorder=3)
    ax.axvline(POLICY_START, color=MUTED, linestyle=(0, (4, 3)), linewidth=1.2, zorder=1)
    ax.text(
        POLICY_START + pd.Timedelta(hours=12),
        7150,
        "Jan 5: congestion pricing starts",
        fontsize=9,
        color=MUTED,
        va="top",
    )
    ax.set_ylim(2800, 7300)
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO, interval=2))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.set_ylabel("Sampled trips per day", color=MUTED, fontsize=10)
    style(ax)
    ax.set_title(
        "Sampled trips rose 5% in the 21 days after January 5",
        loc="left",
        fontsize=12.5,
        fontweight="bold",
        color=INK,
        pad=24,
    )
    ax.text(
        0,
        1.03,
        "Daily sampled Uber trips; shaded: matched 21-day windows (descriptive, not causal)",
        transform=ax.transAxes,
        fontsize=9.5,
        color=MUTED,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", type=Path, default=ROOT / "build")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/images/findings.png")
    args = parser.parse_args()
    zones = pd.read_csv(args.build / "zones.csv")
    daily = pd.read_csv(args.build / "daily.csv")
    providers = json.loads((args.build / "analytics.json").read_text())["providers"]
    overall_wait = next(p["wait_minutes"] for p in providers if p["provider_name"] == "Uber")
    fig, (left, right) = plt.subplots(
        1, 2, figsize=(14, 5.2), gridspec_kw={"width_ratios": [1, 1.15], "wspace": 0.42}
    )
    long_waits(left, zones, overall_wait)
    daily_trips(right, daily)
    fig.text(
        0.01,
        -0.03,
        "Source: NYC TLC High Volume FHV trip records, Dec 2024 - Jan 2025, seeded 1% sample "
        "(415,080 accepted trips).",
        fontsize=8.5,
        color=MUTED,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output, dpi=150, bbox_inches="tight", facecolor="white")
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
