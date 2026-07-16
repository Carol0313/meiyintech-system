#!/usr/bin/env python3
"""???????? JSON ? static/data/??????????"""
import os
import sys
import urllib.request

BASE = 'https://raw.githubusercontent.com/modood/Administrative-divisions-of-China/master/dist/'
FILES = ['provinces.json', 'cities.json', 'areas.json', 'streets.json']

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGET = os.path.join(ROOT, 'static', 'data')


def main():
    os.makedirs(TARGET, exist_ok=True)
    for name in FILES:
        path = os.path.join(TARGET, name)
        url = BASE + name
        print('Downloading', url, '...')
        urllib.request.urlretrieve(url, path)
        print('  ->', path, os.path.getsize(path), 'bytes')
    print('Done.')


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        print('Failed:', e, file=sys.stderr)
        sys.exit(1)
