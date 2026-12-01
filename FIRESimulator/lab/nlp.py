"""Local, rule-based interpretation of descriptions for the Life Plan review step."""
import re


AMOUNT = re.compile(r'(?<![\w$])(?P<symbol>\$\s*)?(?P<number>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)'
                    r'(?:\s*(?P<unit>mm|million|thousand|k|m))?\b', re.I)
MULT = {'k': 1e3, 'thousand': 1e3, 'm': 1e6, 'mm': 1e6, 'million': 1e6}
FREQ = [
    (r'bi-?weekly|fortnightly|every (?:two|2) weeks|every other week', 'biweekly'),
    (r'twice (?:a|per|each) month|semi-?monthly|bi-?monthly', 'bimonthly'),
    (r'semi-?annual(?:ly)?|biannual(?:ly)?|twice (?:a|per|each) year|every (?:six|6) months', 'biannual'),
    (r'weekly|(?:per|a|each|every) week|/\s*(?:wk|week)', 'weekly'),
    (r'monthly|(?:per|a|each|every) month|/\s*(?:mo|month)', 'monthly'),
    (r'quarterly|(?:per|a|each|every) quarter|every (?:three|3) months', 'quarterly'),
    (r'yearly|annual(?:ly)?|(?:per|a|each|every) year|/\s*(?:yr|year)|per annum', 'yearly'),
]
ACCOUNTS = [
    (r'roth\s*401\s*\(?k\)?', 'Roth 401(k)', 'employer', 'posttax'),
    (r'roth\s*403\s*\(?b\)?', 'Roth 403(b)', 'employer', 'posttax'),
    (r'\b401\s*\(?k\)?', '401(k)', 'employer', 'pretax'),
    (r'\b403\s*\(?b\)?', '403(b)', 'employer', 'pretax'),
    (r'\b457\s*\(?b?\)?', '457(b)', 'employer', 'pretax'),
    (r'\btsp\b|thrift savings', 'TSP', 'employer', 'pretax'),
    (r'\broth\b', 'Roth IRA', 'ira', 'posttax'),
    (r'\bira\b|rollover', 'IRA', 'ira', 'pretax'),
    (r'\bhsa\b|health savings', 'HSA', 'hsa', 'pretax'),
    (r'\b529\b|college (?:fund|savings)', '529 plan', 'education', 'posttax'),
    (r'crypto|bitcoin|private equity|\bangel\b', 'Alternative investments', 'alt', 'posttax'),
    (r'brokerage|taxable account|stocks?\b|index funds?|\betfs?\b|mutual funds?|investments?|invested',
     'Brokerage', 'taxable', 'posttax'),
    (r'emergency fund|savings|checking|cash|money market|\bcd\b', 'Cash savings', 'cash', 'none'),
]
EXPENSES = [
    (r'\brent\b', 'Rent'), (r'mortgage', 'Mortgage'), (r'grocer|food', 'Groceries'),
    (r'child ?care|daycare', 'Childcare'), (r'(?:car|auto) (?:payment|loan)', 'Car payment'),
    (r'student loan', 'Student loans'), (r'insurance', 'Insurance'), (r'utilit|electricity|water bill', 'Utilities'),
    (r'phone|internet', 'Phone and internet'), (r'travel|vacation', 'Travel'),
    (r'tuition|college|school', 'Education'), (r'subscription', 'Subscriptions'),
    (r'medical|healthcare', 'Medical costs'),
]
PASSIVE = [(r'social security', 'Social Security'), (r'pension', 'Pension'), (r'annuit', 'Annuity'),
           (r'royalt', 'Royalties'), (r'dividend', 'Dividends')]
MONEY_OUT = r'\b(?:spend(?:s|ing)?|spent|pay(?:s|ing)?|paid|owe[sd]?|costs?|budget(?:ed)?|expenses?|bills?)\b'
MONEY_IN = (r'\b(?:earn(?:s|ed|ing)?|mak(?:e|es|ing)|salary|income|wages?|paychecks?|take[- ]home|bonuses?|bonus|'
            r'receiv(?:e|es|ed|ing)|gets? amount|collect(?:s|ed)?|brings? in|side (?:hustle|gig)|freelanc\w*|consult\w*)\b')
PAY_IN = r"\b(?:(?:gets?|am|is|was|are|were|i'm) paid|pays? (?:me|us)|take[- ]home pay|my pay)\b"
RENT_IN = (r'\brental income\b|\b(?:tenant|tenants)\b|\brent (?:out|received|income)\b|'
           r'\b(?:earn\w*|collect\w*|receiv\w*|make\w*|get)\b.*\b(?:rent|rental)\b')
TRANSFER = r'\b(?:contribut(?:e|es|ing|ion|ions)|deposit(?:s|ing)?|transfer(?:s|ring)?|put(?:ting)?|invest(?:s|ing)?|sav(?:e|es|ing))\b'
EVENTS = [
    (r'\binherit\w*|\bbequest\b', 'income', 'Inheritance'),
    (r'\b(?:home|house|property) sale\b|\b(?:sell(?:ing)?|sold)\b.*\b(?:home|house|property)\b', 'income', 'Home sale proceeds'),
    (r'\bdown[- ]?payment\b', 'expense', 'Down payment'),
    (r'\b(?:home|house) purchase\b|\b(?:buy(?:ing)?|purchas\w*)\b.*\b(?:home|house)\b', 'expense', 'Home purchase'),
    (r'\b(?:new car|car purchase)\b|\b(?:buy(?:ing)?|purchas\w*)\b.*\b(?:car|vehicle)\b', 'expense', 'Car purchase'),
    (r'\bwedding\b', 'expense', 'Wedding'),
    (r'\b(?:get|receive|expect)\b.*\bgift\b|\bgift from\b', 'income', 'Gift'),
    (r'\b(?:give|send)\b.*\bgift\b|\bgift to\b', 'expense', 'Gift'),
    (r'\bwindfall\b', 'income', 'Windfall'),
]
ONCE = r'\b(?:life event|one[- ](?:time|off)|lump[- ]sum|just once|once(?! (?:a|per|each|every)\b)|single payment)\b'
AGE = r'(\d{1,3})\b(?![.,]\d|\s*%|\s*(?:dollars?|thousand|million)\b)'
AT_AGE = re.compile(r"\b(?:at(?: the)?(?: age(?: of)?)?|aged?|when (?:i|we)(?: turn| reach| am| are|'m|'re))\s+" + AGE)
START = re.compile(r'\b(?:start(?:s|ing)?|begin(?:s|ning)?|from)\s+(?:at\s+)?(?:age\s+)?' + AGE)
END = re.compile(r'\b(?:until|till|through|stop(?:ping)?(?: work(?:ing)?)?|retire[sd]?|ends?)\s+(?:at\s+)?(?:age\s+)?' + AGE)
YEAR_COUNTS = dict(zip('one two three four five six seven eight nine ten'.split(), range(1, 11)))
RELATIVE = re.compile(r'\bin (\d{1,2}|' + '|'.join(YEAR_COUNTS) + r') years?\b|\bnext year\b')


def _money_matches(text):
    """Only money counts: not plan ages, pay intervals, percentages or account product numbers."""
    for timing in (START, END, AT_AGE, RELATIVE):
        text = timing.sub(lambda m: ' ' * len(m[0]), text)
    for m in AMOUNT.finditer(text):
        raw, unit = m['number'], (m['unit'] or '').lower()
        if not m['symbol']:
            if re.match(r'\s*(?:%|percent\b|years?\b|months?\b|weeks?\b)', text[m.end():]):
                continue
            if raw in ('401', '403', '457', '529') and not re.match(r'\s+dollars?\b', text[m.end():]):
                continue
            if not unit and re.search(r'\b(?:in|by|during)\s*$', text[:m.start()]) and len(raw) == 4:
                continue
        yield m


def _pct_match(text, pattern):
    number = r'([+-]?\d+(?:\.\d+)?)\s*(?:%|percent)'
    return re.search(number + r'\s*(?:' + pattern + r')\b|\b(?:' + pattern + r')\s*(?:of|at|is|=)?\s*' + number, text)


def _pct(text, pattern):
    m = _pct_match(text, pattern)
    return float(m.group(1) or m.group(2)) if m else None


def _split_items(text, separator):
    # Keep qualifiers ("and a 4% match", "at age 45, ...") attached to their amount.
    current, has_amount = '', False
    for part in re.split(separator, text, flags=re.I):
        part = part.strip(' ,')
        if not part:
            continue
        money = next(_money_matches(part.lower()), None) is not None
        if has_amount and (money or re.match(r'(?:i|we) (?:have|earn|pay|spend|make)\b', part, re.I)):
            yield current
            current, has_amount = '', False
        current = f'{current} {part}'.strip()
        has_amount = has_amount or money
    if current:
        yield current


def _clauses(text):
    for sentence in re.split(r'[;\n!?]+|\.(?=\s|$)', text):
        for clause in _split_items(sentence, r'\s+(?:and|plus|but)\s+'):
            yield from _split_items(clause, r',(?=\s|[a-z$])')


def _label(text, choices):
    return next((name for pattern, name in choices if re.search(pattern, text)), None)


def _frequency(text):
    # "My salary is $80k a year, paid biweekly" describes annual dollars, not $80k per paycheck.
    after_amount = text.partition('amount')[2].strip()
    for pattern, name in FREQ:
        if re.match(r'(?:' + pattern + r')\b', after_amount):
            return name
    if re.search(r'\b(?:annual|yearly) (?:base )?salary\b', text):
        return 'yearly'
    return next((name for pattern, name in FREQ if re.search(r'(?:' + pattern + r')\b', text)), None)


def _timing(text, scenario):
    end = END.search(text)
    start_text = END.sub(' ', text)
    start = START.search(start_text) or AT_AGE.search(start_text)
    relative = RELATIVE.search(text)
    age = int(start[1]) if start else None
    if age is None and relative and scenario is not None:
        age = scenario.age + int(YEAR_COUNTS.get(relative[1], relative[1] or 1))
    return age, int(end[1]) if end else None


def _account_draft(account, amount, text, match):
    name, atype, ctype = account
    item = dict(kind='account', name=name, amount=amount, frequency='yearly', account_type=atype, contribution_type=ctype)
    if match is not None and atype == 'employer':
        item.update(employer_match_pct=match, savings_level='match')
    if re.search(r'\bmax(?:ing|es|ed)?\b', text):
        item['savings_level'] = 'max'
    return item


def _account_rates(text):
    rates = {}
    for key, pattern in [('return_pct', r'(?:(?:average|expected|annual|yearly) )*returns?|earns?|earning|yielding'),
                         ('volatility_pct', r'(?:annual )?volatility')]:
        m = _pct_match(text, pattern)
        if m:
            rates[key] = float(m[1] or m[2])
            # "earning 7% a year" qualifies a balance; it isn't a second, yearly income.
            after = re.sub(r'^\s*(?:a year|per year|annually|yearly)\b', '', text[m.end():])
            text = text[:m.start()] + ' ' + after
    return text, rates


def _event_draft(named_event, expense, passive, incoming, outgoing, text, amount, age):
    if named_event:
        kind, name = named_event
        if (kind == 'income' and outgoing) or (kind == 'expense' and incoming and not outgoing):
            return 'Describe the money coming in and the money going out separately.'
    elif outgoing or (expense and not (incoming or passive)):
        kind, name = 'expense', expense or 'One-time expense'
    elif incoming or passive or re.search(r'\bproceeds\b', text):
        kind, name = 'income', passive or ('Bonus' if 'bonus' in text else 'One-time income')
    else:
        return 'Say whether you will receive or spend this one-time amount.'
    if age is None:
        return 'Include when this life event happens, for example "at age 45" or "in 5 years".'
    taxed = bool(re.search(r'\b(?:bonus|taxable|taxed)\b', text) and
                 not re.search(r'\b(?:not taxed|not taxable|tax[- ]free|untaxed)\b', text))
    return dict(kind=kind, name=name, amount=amount, frequency='once', start_age=age, end_mode='life',
                growth_pct=0, bonus_pct=0, taxed=kind == 'income' and taxed, payroll_taxed=False, tax_deferred=False)


def _parse_clause(clause, scenario):
    """Return a draft or an actionable review note, never a guessed salary for an unknown amount."""
    text = clause.lower()
    values = list(_money_matches(text))
    bonus = _pct(text, r'(?:annual )?bonus')
    match = _pct(text, r'(?:employer )?match(?:es|ing)?')
    growth = _pct(text, r'(?:annual )?raises?|growth|increases?|inflation|cost of living')
    if not values:
        extra = {k: v for k, v in [('bonus_pct', bonus), ('employer_match_pct', match), ('growth_pct', growth)] if v is not None}
        return {'_attach': extra} if extra else 'Include a dollar amount.'
    if len(values) != 1:
        return 'Give each amount its own description.'
    if re.search(r"\b(?:do not|don't|no longer|won't)\s+(?:have|make|earn|pay|spend|buy|receive|contribute)\b", text):
        return 'Describe an item you want included, rather than one to leave out.'
    money = values[0]
    if text[:money.start()].rstrip().endswith('-'):
        return 'Give a positive amount and say whether it comes in or goes out.'
    amount = float(money['number'].replace(',', '')) * MULT.get((money['unit'] or '').lower(), 1)
    if amount >= 1e12:
        return 'The amount must be less than one trillion dollars.'
    # A dollar value like "$401k" is not evidence that the account is a 401(k).
    text = ' '.join((text[:money.start()] + ' amount ' + text[money.end():]).split())
    account = next(((name, atype, ctype) for pattern, name, atype, ctype in ACCOUNTS if re.search(pattern, text)), None)
    text, rates = _account_rates(text) if account else (text, {})
    freq = _frequency(text)
    age, end_age = _timing(text, scenario)
    if scenario is not None:
        lo, hi = scenario.age + 1, scenario.plan_to_age - 1
        if any(v is not None and not lo <= v <= hi for v in (age, end_age)):
            return f'Use an age between {lo} and {hi} for this plan.'
    if end_age is not None and age is not None and end_age < age:
        return 'The end age must not be before the start age.'

    expense = _label(text, EXPENSES)
    passive = _label(text, PASSIVE)
    incoming = re.search(MONEY_IN, text) or re.search(PAY_IN, text)
    outgoing = re.search(MONEY_OUT, re.sub(PAY_IN, ' ', text))
    if incoming and re.search(r'\bpaid (?:bi-?)?(?:weekly|monthly|annually)\b', text):
        outgoing = False
    if re.search(RENT_IN, text) and not outgoing:
        passive = 'Rental income'
    if re.search(r'\b(?:make|making)\b.*\bpayments?\b', text):
        incoming, outgoing = False, True

    named_event = next(((k, n) for pattern, k, n in EVENTS if re.search(pattern, text)), None)
    once = re.search(ONCE, text)
    if not (named_event or freq or account) and (once or age is not None):
        if re.search(r'\b(?:buy(?:ing)?|purchase)\b', text):
            named_event = 'expense', expense or 'Purchase'
        elif re.search(r'\b(?:sell(?:ing)?|sold|sale proceeds)\b', text):
            named_event = 'income', 'Sale proceeds'
    holding = re.search(r'\b(?:have|has|balance|worth|held|saved|sitting)\b', text)
    if re.search(r'\b(?:loans?|mortgage|debt|credit card)\b', text) and re.search(r'\b(?:balance|owe|principal)\b', text) and not freq:
        return 'For debt, describe the payment amount and frequency rather than the outstanding balance.'
    if not account and re.search(r'\bsaved\b', text):
        account = ('Cash savings', 'cash', 'none')
    if re.search(TRANSFER, text) and not (outgoing or incoming or re.search(r'\bbalance\b', text)):
        return 'Describe the current account balance rather than a transfer or contribution.'
    partner = re.search(r'\b(?:wife|husband|spouse|partner|girlfriend|boyfriend|fianc[ée]e?)\b', text)
    if (account and not (once or incoming or outgoing or passive) and (holding or not named_event)
            and (holding or not expense or 'fund' in text)):
        if freq:
            return 'For an account, give its current balance, not a recurring amount.'
        item = _account_draft(account, amount, text, match)
        item.update(rates)
        if partner:
            item['name'] += ' (partner)'
        return item

    if once and freq:
        return 'Specify either a one-time event or a recurring frequency.'
    # Tuition, for example, can be a regular bill, a 529 balance or a one-year event.
    dated_payment = (age is not None and not (freq or START.search(text) or end_age or account or passive)
                     and re.search(r'\b(?:tuition|college|bonus|pay|spend|receive)\b', text)
                     and not re.search(r'\b(?:salary|wages?|paychecks?|rent|mortgage)\b', text))
    if not freq and (once or named_event or dated_payment):
        return _event_draft(named_event, expense, passive, incoming, outgoing, text, amount, age)

    if named_event and freq:
        if named_event[0] == 'income' and not outgoing:
            passive = named_event[1]
        elif named_event[0] == 'expense':
            expense = named_event[1]
    if not freq and re.search(r'\b(?:per|a|an|each|every) (?:hour|day|paycheck)\b|/(?:hr|day)\b|\b(?:hourly|daily)\b', text):
        return 'Give the amount per week, month or year instead of an hourly, daily or per-paycheck figure.'
    if outgoing or (expense and not (passive or incoming)):
        item = dict(kind='expense', name=expense or 'Living costs', frequency=freq or 'monthly',
                    growth_pct=3 if growth is None else growth, end_mode='life')
    elif incoming or passive:
        name = passive or ('Side income' if re.search(r'side (?:hustle|gig)|freelanc|consult', text) else 'Salary')
        net_pay = bool(re.search(r'\b(?:take[- ]home|after[- ]tax|net pay)\b', text))
        item = dict(kind='income', name=name + (' (partner)' if partner else ''), frequency=freq or 'yearly',
                    growth_pct=growth if growth is not None else (2 if passive else 3), bonus_pct=bonus or 0,
                    taxed=not net_pay, payroll_taxed=not passive and not net_pay, end_mode='life' if passive else 'fi')
        if passive == 'Social Security' and age is None and (scenario is None or scenario.age < 67 < scenario.plan_to_age):
            age = 67
    else:
        return 'Say whether this is income, spending, an account balance or a one-time event.'
    item['amount'] = amount
    if age is not None:
        item['start_age'] = age
    if end_age is not None:
        item.update(end_mode='age', end_age=end_age)
    elif re.search(r'until (?:i retire|we retire|fi\b|financial independence|retirement)', text):
        item['end_mode'] = 'fi'
    return item


def parse(text, scenario=None, premium=False):
    """Build reviewable drafts; unrecognized or incomplete clauses never become plan items."""
    items, notes = [], []
    for clause in _clauses(str(text or '')[:2000].replace('\u2019', "'")):
        draft = _parse_clause(clause, scenario)
        if isinstance(draft, str):
            notes.append(f'"{clause}": {draft}')
        elif '_attach' in draft:
            extra = draft['_attach']
            target = items[-1] if items else {}
            if 'employer_match_pct' in extra and target.get('account_type') == 'employer':
                target.update(employer_match_pct=extra['employer_match_pct'], savings_level='match')
            elif 'employer_match_pct' not in extra and target.get('kind') == 'income' and target['frequency'] != 'once':
                target.update(extra)
            else:
                notes.append(f'"{clause}": Put this percentage next to the item it describes.')
        elif len(items) == 12:
            notes.append('Review up to 12 items at a time; enter the rest separately.')
            break
        else:
            if not premium and ('return_pct' in draft or 'volatility_pct' in draft):
                draft.pop('return_pct', None)
                draft.pop('volatility_pct', None)
                notes.append(f"{draft['name']}: The balance is included. Custom return and volatility require Premium.")
            items.append(draft)
    return items, notes
