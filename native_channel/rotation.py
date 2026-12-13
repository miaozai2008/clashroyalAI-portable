def rotation(before, after, slot):
    """Require the exact hand and queue transition, including the recycled card."""
    hand, cycle = before['hand'], before['cycle']
    if (before['owner'] != after['owner'] or before['deck'] != after['deck']
            or not cycle or len(hand) != 4 or type(slot) is not int or not 0 <= slot < 4
            or sorted(hand + cycle) != list(range(8))):
        return False
    expected = hand.copy()
    expected[slot] = cycle[0]
    return after['hand'] == expected and after['cycle'] == cycle[1:] + [hand[slot]]
