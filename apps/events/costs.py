from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

CENT = Decimal("0.01")


def parse_trade_price(value):
    try:
        price = Decimal((value or "").replace("৳", "").replace(",", "").strip())
        if price.is_finite() and 0 <= price < Decimal("10000000000"):
            return price.quantize(CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        pass
    return None


def transfer_trade_value(products, components, quantity, deductions):
    remaining = {pk: count * quantity for pk, count in components.items()}
    total = Decimal("0.00")
    for deduction in deductions:
        pk = deduction["lot"].product_id
        units = deduction["quantity"]
        remaining[pk] -= units
        price = parse_trade_price(deduction["trade_price"])
        fallback = parse_trade_price(products[pk].trade_price)
        if price is None or (price == 0 and fallback):
            price = fallback
        if price is None:
            return None
        total += units * price
    for pk, units in remaining.items():
        if units:
            price = parse_trade_price(products[pk].trade_price)
            if price is None:
                return None
            total += units * price
    return total


def event_product_trade_value(line):
    total = Decimal("0.00")
    priced_quantity = 0
    for transfer in line.transfers.all():
        if transfer.trade_value is not None:
            total += transfer.trade_value
            priced_quantity += transfer.quantity
    unpriced_quantity = line.quantity - priced_quantity
    if not unpriced_quantity:
        return total, False

    product = line.product
    if product.is_grouped:
        costs = [(parse_trade_price(item.child.trade_price), item.quantity) for item in product.group_items.all()]
        price = sum(cost * count for cost, count in costs) if costs and all(cost is not None for cost, _ in costs) else None
    else:
        price = parse_trade_price(product.trade_price)
    return (total + price * unpriced_quantity if price is not None else None), True


def event_unit_trade_price(line):
    total, estimated = event_product_trade_value(line)
    if total is None:
        return None, estimated
    return (total / line.quantity).quantize(CENT, rounding=ROUND_HALF_UP), estimated
