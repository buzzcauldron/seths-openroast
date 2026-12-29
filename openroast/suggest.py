# -*- coding: utf-8 -*-
# Released under GPLv3
"""A recipe to begin with, from the bean and the degree of roast.

The temperatures are of the SR700's own sensor. In 60 published SR700 roasts
(github.com/philstyle/roast_log) it read about 427 at first crack, and some 24
more than a probe in the beans. The degrees of roast are the usual bean
temperatures plus that. How the kinds of coffee differ is common roasting
advice; it was not measured.
"""
import re
import urllib.parse

CRACK = 427             # deg F
MOST_SHIFT = 40         # for a roaster whose first crack is earlier
MOST_LATER = 73         # and later: a real one was at 481
HOTTEST = 510           # no suggestion goes beyond

# The first guess climbs on until first crack, but not beyond this.
GUESS_ENDS = 500
GUESS_CLIMB = 8         # deg F in each step of 30 seconds
# level: seconds from first crack to the drop. In published SR700 roasts, of any
# level, it is 3:12 (the median of 74).
AFTER_CRACK = {'City': 90, 'City+': 150, 'Full City': 180, 'Full City+': 210}

# name: (sensor at the end, what it is)
LEVELS = {
    'City': (444, 'Light. First crack is just over.'),
    'City+': (452, 'Light to medium.'),
    'Full City': (460, 'Medium. Shortly before second crack.'),
    'Full City+': (468, 'Medium to dark. At the first snaps of second crack.'),
}

# name: (level, why, steps before the last two)
KINDS = {
    'Ethiopia, washed': (
        'City', 'Light, to keep the florals and acidity.',
        ((290, 60, 9), (330, 75, 9), (370, 90, 8), (400, 90, 7), (420, 75, 7))),
    'Ethiopia, natural': (
        'City+', 'A gentler start, as naturals scorch sooner.',
        ((275, 75, 9), (315, 90, 9), (355, 90, 8), (392, 90, 7), (418, 75, 7))),
    'Kenya and other dense, washed': (
        'City+', 'More heat early, a short finish to keep the fruit.',
        ((300, 60, 9), (345, 75, 9), (385, 75, 8), (412, 75, 7), (428, 75, 7))),
    'Colombia and other washed': (
        'City+', 'An even climb.',
        ((285, 60, 9), (330, 75, 9), (370, 90, 8), (402, 90, 7), (424, 90, 7))),
    'Other natural or honey': (
        'City+', 'A gentler start, as naturals and honeys scorch sooner.',
        ((275, 75, 9), (315, 90, 9), (355, 90, 8), (392, 90, 7), (420, 90, 7))),
    'Brazil and other soft, natural': (
        'Full City',
        'Slow drying and little heat early. First crack can be quiet.',
        ((265, 90, 9), (305, 90, 9), (345, 90, 8), (385, 90, 7), (415, 90, 7))),
    'Sumatra and other wet-hulled': (
        'Full City',
        'Uneven color and a quiet first crack: go by time and smell.',
        ((272, 75, 9), (315, 90, 9), (355, 90, 8), (392, 90, 7), (418, 90, 7))),
    'Decaf': (
        'City+', 'A gentle start and less heat before first crack, which can '
        'be quiet and then go fast. Decaf looks darker than it is.',
        ((265, 90, 9), (305, 90, 9), (345, 90, 8), (385, 90, 7), (412, 90, 7))),
}
OTHER = 'Colombia and other washed'
NATURAL = 'Other natural or honey'
_ETHIOPIA, _DENSE = 'Ethiopia, washed', 'Kenya and other dense, washed'
_SOFT, _HULLED = ('Brazil and other soft, natural',
                  'Sumatra and other wet-hulled')

# origin: (kind as it is usually processed, other names that stand for it)
ORIGINS = {
    'Ethiopia': (_ETHIOPIA, (
        'yirgacheffe', 'yirga', 'sidamo', 'sidama', 'guji', 'harrar', 'harar',
        'limu', 'jimma', 'agaro', 'kochere', 'gedeb')),
    'Kenya': (_DENSE, ('nyeri', 'kirinyaga', 'kiambu', 'embu', 'muranga')),
    'Rwanda': (_DENSE, ('nyamasheke', 'rulindo')),
    'Burundi': (_DENSE, ('kayanza', 'ngozi')),
    'Tanzania': (_DENSE, ('kilimanjaro', 'mbeya')),
    'Uganda': (_DENSE, ('bugisu', 'sipi')),
    'Congo': (_DENSE, ('kivu',)),
    'Malawi': (_DENSE, ()),
    'Zambia': (_DENSE, ()),
    'Yemen': (NATURAL, ('mokha', 'haraaz')),
    'Colombia': (OTHER, ('huila', 'nari\u00f1o', 'narino', 'cauca', 'tolima',
                         'antioquia', 'urrao', 'inza')),
    'Guatemala': (OTHER, ('huehuetenango', 'antigua', 'atitlan',
                          'acatenango', 'xinabajul')),
    'Costa Rica': (OTHER, ('tarrazu', 'tarraz\u00fa')),
    'Honduras': (OTHER, ('marcala', 'copan')),
    'El Salvador': (OTHER, ('santa ana', 'apaneca')),
    'Nicaragua': (OTHER, ('jinotega', 'matagalpa', 'nueva segovia')),
    'Panama': (OTHER, ('boquete', 'volcan')),
    'Mexico': (OTHER, ('chiapas', 'oaxaca', 'veracruz')),
    'Peru': (OTHER, ('cajamarca', 'cusco', 'jaen')),
    'Bolivia': (OTHER, ('caranavi',)),
    'Ecuador': (OTHER, ('loja', 'pichincha')),
    'Dominican Republic': (OTHER, ()),
    'Haiti': (OTHER, ()),
    'Jamaica': (OTHER, ('blue mountain',)),
    'Puerto Rico': (OTHER, ()),
    'Hawaii': (OTHER, ('kona', 'kau', 'maui')),
    'Papua New Guinea': (OTHER, ('png', 'kainantu', 'aiyura')),
    'Timor-Leste': (OTHER, ('timor', 'ermera')),
    'Java': (OTHER, ()),
    'China': (OTHER, ('yunnan',)),
    'Thailand': (OTHER, ()),
    'Vietnam': (OTHER, ()),
    'Brazil': (_SOFT, ('brasil', 'cerrado', 'sul de minas', 'mogiana')),
    'India': (_SOFT, ('monsooned', 'malabar', 'mysore')),
    'Sumatra': (_HULLED, ('mandheling', 'lintong', 'aceh', 'gayo',
                          'indonesia')),
    'Sulawesi': (_HULLED, ('toraja',)),
    'Flores': (_HULLED, ()),
}
_WASHED = r'fully washed|washed|wet[- ]process'
_NATURAL = r'natural|dry[- ]process|honey|miel'
LONGEST_PAGE = 60000     # letters, and lines:
MOST_LINES = 1500


def _has(words, text):
    """As words of their own: Java is not in javascript."""
    return re.search(r'(?<!\w)(?:%s)(?!\w)' % words, text) is not None


def origin_of(text):
    """The origin that is named first in a text, or None."""
    text, found = text.lower(), []
    for origin, (_, names) in ORIGINS.items():
        words = '|'.join(re.escape(n) for n in (origin.lower(),) + names)
        match = re.search(r'(?<!\w)(?:%s)(?!\w)' % words, text)
        if match:
            found.append((match.start(), origin))
    return min(found)[1] if found else None


def kind_of(bean, process=''):
    """The kind that the name of a bean speaks of, or None. process: more
    text about how it was processed."""
    name = '%s %s' % (bean.lower(), process.lower())
    if _has(r'decaf|decaffeinated|swp', name):
        return 'Decaf'
    if _has(r'wet[- ]hulled|giling basah', name):
        return _HULLED
    origin = origin_of(bean)
    natural = _has(_NATURAL, name)
    if origin is None:
        return NATURAL if natural else OTHER if _has(_WASHED, name) else None
    kind = ORIGINS[origin][0]
    if kind == _ETHIOPIA:
        return 'Ethiopia, natural' if natural else kind
    if natural and kind != _SOFT:
        return NATURAL
    if not natural and _has(_WASHED, name):
        return kind if kind in (_DENSE, OTHER) else OTHER
    return kind


def levels_in(text):
    """The degrees of roast that a recommendation names, light to dark. What
    is darker than the darkest here counts as that."""
    text = re.sub(r'\s*(?:\+|\bplus\b)', '+', text.lower())
    names = list(LEVELS)
    found = set()
    for match in re.finditer(r'full[ -]city\+?|city\+?|vienna|french', text):
        word = match.group().replace('-', ' ')
        found.add(names[-1] if word in ('vienna', 'french')
                  else names[[n.lower() for n in names].index(word)])
    if not found:
        return []
    places = [names.index(n) for n in found]
    return names[min(places):max(places) + 1]


def _after(label, lines):
    """What a page says behind a label, on the same line or the next."""
    for i, line in enumerate(lines):
        match = re.match(r'(?:%s)\b\s*:?\s*(.*)' % label, line, re.IGNORECASE)
        if match:
            rest = match.group(1) or (lines[i + 1] if i + 1 < len(lines) else '')
            return rest[:200]
    return ''


def name_in_link(text):
    """The name of a bean from the link to its page, or ''. Fetches nothing."""
    text = text.strip()
    if len(text) > 2000 or not re.match(r'(?:https?://|www\.)\S+$', text, re.I):
        return ''
    path = re.sub(r'^(?:https?://)?[^/?#]*', '', text, flags=re.I)
    path = re.split(r'[?#]', path)[0].rstrip('/')
    words = re.sub(r'\.html?$', '', path.rsplit('/', 1)[-1])
    words = re.split(r'[-_+\s]+', urllib.parse.unquote(words))
    if len(words) > 1 and words[-1].isdigit():
        words.pop()             # the number of the article
    name = ' '.join(w.upper() if w in ('swp', 'aa', 'ab', 'png') else
                    w[:1].upper() + w[1:] for w in words if w.isprintable())
    return name[:70] if kind_of(name) else ''


def read_page(text):
    """What the copied text of a bean's page says: {'name', 'kind', 'levels'}.
    Each can be empty. Only made out from words, so show it to the user."""
    link = name_in_link(text)
    if link:
        return dict(name=link, kind=kind_of(link), levels=[])
    lines = [' '.join(line.split()) for line in text[:LONGEST_PAGE].splitlines()]
    lines = [line for line in lines if line][:MOST_LINES]
    process = _after(r'process(?:ing)?(?: method| type)?', lines)
    country = _after(r'country|origin', lines)
    advice = _after(r'(?:roast(?:ing)? recommendations?|recommended roasts?'
                    r'(?: level)?|roast levels?)', lines)
    if not levels_in(advice):       # some only say it in a sentence
        spoken = re.search(r'\b(?:full[ -])?city\s?\+?\s*(?:to|-|\u2013)\s*'
                           r'(?:full[ -]city\s?\+?|city\s?\+|vienna|french)',
                           '\n'.join(lines), re.IGNORECASE)
        advice = spoken.group() if spoken else ''
    # A title has more than the bare name of a country, as in a menu, and is
    # shorter than a sentence.
    names = [line for line in lines if 1 < len(line.split()) and
             len(line) <= 70 and len(line.split()) > len((origin_of(line) or '').split()) and
             not line.endswith('.') and ':' not in line and
             not re.match(r'(country|origin|region|process|roast)', line,
                          re.IGNORECASE) and
             (origin_of(line) or _has(r'decaf|blend', line.lower()))]
    # Menus and other beans are on the page too.
    same = [n for n in names if origin_of(n) == origin_of(country)]
    name = ((same if origin_of(country) else names) or [''])[0]
    kind = kind_of(name if origin_of(name) else '%s %s' % (name, country),
                   process)
    return dict(name=name, kind=kind, levels=levels_in(advice))


def climb(points):
    """[(temp, seconds, fan)] as an even climb in steps of 30 seconds. Big
    steps would make the heat swing. A step lasts a second more than it says."""
    result, before = [], 250
    for temp, seconds, fan in points:
        count = max(1, round(seconds / 30))
        for i in range(1, count + 1):
            result.append((round(before + (temp - before) * i / count), 29, fan))
        before = temp
    return tuple(result)


def first_guess(bean, kind, level):
    """A recipe that climbs until first crack is marked. The rest is then made
    by after_crack(). Without a mark it cools at GUESS_ENDS."""
    result = recipe(bean, kind, level)
    steps = [dict(s) for s in result['steps'] if not s.get('cooling') and
             s['targetTemp'] <= KINDS[kind][2][-1][0]]
    while steps[-1]['targetTemp'] < GUESS_ENDS:
        steps.append(dict(
            targetTemp=min(GUESS_ENDS, steps[-1]['targetTemp'] + GUESS_CLIMB),
            sectionTime=29, fanSpeed=6))
    steps.append(dict(result['steps'][-1]))
    result.update(
        roastName='%s, first guess' % (bean or kind), firstGuess=level,
        steps=steps, totalTime=sum(s['sectionTime'] for s in steps))
    result['roastDescription']['description'] = (
        '%s\n\n4oz batch. First step is on an EMPTY roaster. Drop beans at 5sec '
        'remaining.\n\nThe temperature climbs until you press 1C START at the '
        'first cracks. From there the recipe goes on for %d seconds to %s, and '
        'cools. That roast is saved as a recipe.\n\nStay with the roaster. '
        'Without a mark it cools after %d\u00b0F. If you miss the first crack, or '
        'it smokes, press COOL.' % (
            KINDS[kind][1], AFTER_CRACK[level], level, GUESS_ENDS))
    return result


def after_crack(level, crack):
    """The steps from first crack at that temperature to the end."""
    seconds = AFTER_CRACK[level]
    end = max(crack, min(HOTTEST, crack + LEVELS[level][0] - CRACK))
    count = seconds // 30
    return [dict(targetTemp=int(round(crack + (end - crack) * i / count)),
                 sectionTime=29, fanSpeed=6)
            for i in range(1, count + 1)] + [
                dict(cooling=True, sectionTime=180, fanSpeed=9)]


def from_roast(name, level, targets, fans, ounces=None):
    """The recipe that a roast followed. targets and fans: for each second
    until the drop. ounces: of green coffee, if known."""
    steps = []
    for target, fan in zip(targets, fans):
        if target != target or not fan:
            continue
        last = steps[-1] if steps else None
        if last and (last['targetTemp'], last['fanSpeed']) == (target, fan):
            last['sectionTime'] += 1
        elif last and last['sectionTime'] < 3:      # on the way to a new value
            last.update(targetTemp=int(target), fanSpeed=int(fan))
        else:
            steps.append(dict(targetTemp=int(target), fanSpeed=int(fan),
                              sectionTime=0))       # lasts a second more
    steps.append(dict(cooling=True, sectionTime=180, fanSpeed=9))
    return dict(
        roastName=name, creator="Seth's Openroast", batchOz=ounces or 4,
        roastDescription=dict(roastType=level, description=(
            'Made from your own roast, with first crack where you marked it.'
            '\n\n%goz batch. First step is on an EMPTY roaster. Drop beans at '
            '5sec remaining.' % (ounces or 4))),
        bean=dict(region='', country='', source=dict(reseller='', link='')),
        totalTime=sum(s['sectionTime'] for s in steps), steps=steps)


def recipe(bean, kind, level, crack=None):
    """crack: what the sensor of this roaster read at first crack, if known."""
    _, why, steps = KINDS[kind]
    shift = 0
    if crack is not None:
        shift = int(round(min(MOST_LATER, max(-MOST_SHIFT, crack - CRACK))))
    end = LEVELS[level][0]
    # Two last steps go from there to the end of that degree of roast.
    middle = (steps[-1][0] + end) // 2 + 2
    steps = ((250, 30, 9),) + tuple(
        # The start stays as it is, all of the shift is there at first crack.
        (int(round(temp + shift * min(1, max(0, (temp - 250) / (CRACK - 250))))),
         seconds, fan) for temp, seconds, fan in
        climb(steps + ((middle, 75, 6), (end, 75, 6))))
    result = [dict(targetTemp=max(250, min(HOTTEST, temp)), sectionTime=seconds,
                   fanSpeed=fan) for temp, seconds, fan in steps]
    result.append(dict(cooling=True, sectionTime=180, fanSpeed=9))
    text = (
        '%s %s\n\n4oz batch. First step is on an EMPTY roaster. Drop beans at '
        '5sec remaining.\n\nA suggestion, not a tested profile. First crack is '
        'expected near %d on the roaster\'s own sensor%s. Stay with the '
        'roaster, listen for the cracks, and press COOL when it is done, '
        'whatever the clock says.' % (
            why, LEVELS[level][1], CRACK + shift,
            ', as you entered it or marked it' if crack is not None else
            '; yours can differ'))
    return dict(
        roastName='%s, %s' % (bean or kind, level),
        creator="Seth's Openroast",
        roastDescription=dict(roastType=level, description=text),
        bean=dict(region='', country=bean or kind,
                  source=dict(reseller='', link='')),
        totalTime=sum(s['sectionTime'] for s in result), steps=result)
