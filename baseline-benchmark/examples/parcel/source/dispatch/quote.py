from dispatch.fees import parcel_fee


def quote_parcel(weight):
    return parcel_fee(weight)

