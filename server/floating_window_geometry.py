from dataclasses import dataclass


BASE_DPI = 96.0
MIN_WIDTH_DIP = 360.0
MAX_WIDTH_DIP = 720.0
MIN_HEIGHT_DIP = 560.0
MAX_HEIGHT_DIP = 1280.0


@dataclass(frozen=True)
class WindowGeometry:
    dpi: int
    ui_scale: float
    width: int
    height: int
    min_width: int
    max_width: int
    min_height: int
    max_height: int


def _clamp(value, minimum, maximum):
    return max(minimum, min(value, maximum))


def scale_for_dpi(dpi):
    try:
        value = float(dpi)
    except (TypeError, ValueError):
        value = BASE_DPI
    return max(1.0, value / BASE_DPI)


def compute_window_geometry(work_width, work_height, dpi):
    work_width = max(1, int(work_width))
    work_height = max(1, int(work_height))
    ui_scale = scale_for_dpi(dpi)
    high_dpi_progress = _clamp((ui_scale - 1.0) / 0.5, 0.0, 1.0)
    width_ratio = 0.23 + 0.04 * high_dpi_progress
    height_ratio = 0.54 + 0.38 * high_dpi_progress

    min_width = round(MIN_WIDTH_DIP * ui_scale)
    max_width = min(work_width, round(MAX_WIDTH_DIP * ui_scale))
    min_height = min(work_height, round(MIN_HEIGHT_DIP * ui_scale))
    max_height = min(work_height, round(MAX_HEIGHT_DIP * ui_scale))

    width = round(_clamp(work_width * width_ratio, min_width, max_width))
    height = round(_clamp(work_height * height_ratio, min_height, max_height))
    return WindowGeometry(
        dpi=round(ui_scale * BASE_DPI),
        ui_scale=ui_scale,
        width=width,
        height=height,
        min_width=min_width,
        max_width=max_width,
        min_height=min_height,
        max_height=max_height,
    )
