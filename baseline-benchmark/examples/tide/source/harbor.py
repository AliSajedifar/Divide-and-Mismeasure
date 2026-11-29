from forecast import daily_peak


def gate_open(depths):
    return daily_peak(depths) < 4

