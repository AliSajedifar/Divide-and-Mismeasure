from coast.gauge import tide_height


def daily_peak(depths):
    return max(tide_height(depth, 2) for depth in depths)

