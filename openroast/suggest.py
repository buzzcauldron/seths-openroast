# -*- coding: utf-8 -*-
# Released under GPLv3
"""A recipe to begin with, from the bean and the degree of roast.

The temperatures are of the SR700's own sensor. In 60 published SR700 roasts
(github.com/philstyle/roast_log) it read about 427 at first crack, and some 24
more than a probe in the beans. The degrees of roast are the usual bean
temperatures plus that. How the kinds of coffee differ is common roasting
advice; it was not measured.
"""
CRACK = 427             # deg F
MOST_SHIFT = 25         # for a roaster whose first crack is elsewhere
HOTTEST = 475           # no suggestion goes beyond

# name: (sensor at the end, what it is)
LEVELS = {
    'City': (444, 'Light. First crack is just over.'),
    'City+': (452, 'Light to medium.'),
    'Full City': (460, 'Medium. Shortly before second crack.'),
    'Full City+': (468, 'Medium to dark. At the first snaps of second crack.'),
}

# name: (words in the name of a bean, level, why, steps before the last two)
KINDS = {
    'Ethiopia, washed': (
        ('ethiopia', 'yirgacheffe', 'sidam', 'guji'), 'City',
        'Light, to keep the florals and acidity.',
        ((290, 60, 9), (330, 75, 9), (370, 90, 8), (400, 90, 7), (420, 75, 7))),
    'Ethiopia, natural': (
        (), 'City+', 'A gentler start, as naturals scorch sooner.',
        ((275, 75, 9), (315, 90, 9), (355, 90, 8), (392, 90, 7), (418, 75, 7))),
    'Kenya and other dense, washed': (
        ('kenya', 'rwanda', 'burundi', 'tanzania'), 'City+',
        'More heat early, a short finish to keep the fruit.',
        ((300, 60, 9), (345, 75, 9), (385, 75, 8), (412, 75, 7), (428, 75, 7))),
    'Colombia and other washed': (
        ('colombia', 'guatemala', 'costa rica', 'honduras', 'peru', 'mexico',
         'nicaragua', 'salvador', 'panama', 'bolivia', 'ecuador'), 'City+',
        'An even climb.',
        ((285, 60, 9), (330, 75, 9), (370, 90, 8), (402, 90, 7), (424, 90, 7))),
    'Brazil and other soft, natural': (
        ('brazil', 'brasil', 'natural', 'yemen'), 'Full City',
        'Slow drying and little heat early. First crack can be quiet.',
        ((265, 90, 9), (305, 90, 9), (345, 90, 8), (385, 90, 7), (415, 90, 7))),
    'Sumatra and other wet-hulled': (
        ('sumatra', 'sulawesi', 'indonesia', 'flores', 'mandheling', 'lintong',
         'java'), 'Full City',
        'Uneven color and a quiet first crack: go by time and smell.',
        ((272, 75, 9), (315, 90, 9), (355, 90, 8), (392, 90, 7), (418, 90, 7))),
}
OTHER = 'Colombia and other washed'


def kind_of(bean):
    """The kind that the name of a bean speaks of, or None."""
    name = bean.lower()
    natural = 'natural' in name or 'dry process' in name
    for kind, (words, _, _, _) in KINDS.items():
        if any(word in name for word in words):
            if kind == 'Ethiopia, washed' and natural:
                return 'Ethiopia, natural'
            return kind
    return None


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


def recipe(bean, kind, level, crack=None):
    """crack: what the sensor of this roaster read at first crack, if known."""
    _, _, why, steps = KINDS[kind]
    shift = 0
    if crack is not None:
        shift = int(round(min(MOST_SHIFT, max(-MOST_SHIFT, crack - CRACK))))
    end = LEVELS[level][0]
    # Two last steps go from there to the end of that degree of roast.
    middle = (steps[-1][0] + end) // 2 + 2
    steps = ((250, 30, 9),) + tuple(
        (temp + shift, seconds, fan) for temp, seconds, fan in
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
            ', as in your own roasts' if crack is not None else
            '; yours can differ'))
    return dict(
        roastName='%s, %s' % (bean or kind, level),
        creator="Seth's Openroast",
        roastDescription=dict(roastType=level, description=text),
        bean=dict(region='', country=bean or kind,
                  source=dict(reseller='', link='')),
        totalTime=sum(s['sectionTime'] for s in result), steps=result)
