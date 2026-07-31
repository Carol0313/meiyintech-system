# -*- coding: utf-8 -*-
"""china_regions_loader fallback / non-empty province list."""
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse

from utils import china_regions_loader as loader


class ChinaRegionsLoaderTest(SimpleTestCase):
    def setUp(self):
        loader.clear_region_cache()

    def tearDown(self):
        loader.clear_region_cache()

    def test_list_provinces_has_all_mainland(self):
        items = loader.list_provinces()
        names = [i['name'] for i in items if i.get('code') != loader.OTHER_CODE]
        self.assertGreaterEqual(len(names), 31)
        self.assertIn('北京市', names)
        self.assertIn('广东省', names)
        self.assertIn('新疆维吾尔自治区', names)
        self.assertTrue(any(i.get('code') == loader.OTHER_CODE for i in items))

    def test_list_cities_for_beijing(self):
        items = loader.list_cities('11')
        names = [i['name'] for i in items if i.get('code') != loader.OTHER_CODE]
        self.assertTrue(names)

    def test_fallback_when_json_missing(self):
        loader.clear_region_cache()
        original = loader.DATA_DIR
        try:
            loader.DATA_DIR = original / '__missing_regions__'
            loader.clear_region_cache()
            items = loader.list_provinces()
            names = [i['name'] for i in items if i.get('code') != loader.OTHER_CODE]
            self.assertGreaterEqual(len(names), 31)
            cities = loader.list_cities('44')
            city_names = [i['name'] for i in cities if i.get('code') != loader.OTHER_CODE]
            self.assertIn('广州', city_names)
        finally:
            loader.DATA_DIR = original
            loader.clear_region_cache()


class ApiRegionsPublicTest(TestCase):
    def test_province_api_anonymous(self):
        client = Client()
        url = reverse('api_regions')
        response = client.get(url, {'level': 'province'})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get('success'))
        names = [i['name'] for i in data['items'] if i.get('code') != '__OTHER__']
        self.assertGreaterEqual(len(names), 31)
