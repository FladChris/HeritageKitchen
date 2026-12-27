import assert from 'node:assert/strict';
import test from 'node:test';
import { parseIngredients } from '../src/lib/parse-ingredients.ts';

test('Überschriften, Mengen und Freitext bleiben erhalten', () => {
	assert.deepEqual(parseIngredients('Guss:\n1/2 kg Zucker\n2 Pck. Vanillezucker\nSalz nach Geschmack\n3 unbekannt Mehl'), [
		{ kind: 'heading', name: 'Guss' },
		{ kind: 'ingredient', amount: '0.5', unit: 'kg', name: 'Zucker', note: null },
		{ kind: 'ingredient', amount: '2', unit: 'Päckchen', name: 'Vanillezucker', note: null },
		{ kind: 'ingredient', amount: null, unit: null, name: 'Salz nach Geschmack', note: null },
		{ kind: 'ingredient', amount: '3', unit: null, name: 'unbekannt Mehl', note: null }
	]);
});

 test('Bereiche und Angaben nach Bedarf', () => {
	assert.deepEqual(parseIngredients('3-4 Eier\netwas Salz\nnach Geschmack Pfeffer\nn. B. Senf (grober)'), [
		{ kind: 'ingredient', amount: '4', unit: null, name: 'Eier', note: null },
		{ kind: 'ingredient', amount: null, unit: null, name: 'Salz', note: 'etwas' },
		{ kind: 'ingredient', amount: null, unit: null, name: 'Pfeffer', note: 'nach Geschmack' },
		{ kind: 'ingredient', amount: null, unit: null, name: 'Senf (grober)', note: 'nach Belieben' }
	]);
});

test('Webrezepte mit Brüchen, geschützten Leerzeichen und Einheiten', () => {
	for (const [line, amount, unit, name] of [
		['½\u00a0Prise(n) Salz', '0.5', 'Prise', 'Salz'],
		['1½ Zehe(n) Knoblauch', '1.5', 'Zehe', 'Knoblauch'],
		['1 1/2\u202fDose(n) Tomaten', '1.5', 'Dose', 'Tomaten'],
		['0.5 Stange/n Porree', '0.5', 'Stange', 'Porree'],
		['2 Zweig/e Thymian', '2', 'Zweig', 'Thymian'],
		['1.000 g Mehl', '1000', 'g', 'Mehl'],
		['1.000–1.500 g Mehl', '1500', 'g', 'Mehl'],
		['200-250g Mehl', '250', 'g', 'Mehl'],
		['1.500 kg Mehl', '1.5', 'kg', 'Mehl'],
		['250g Mehl', '250', 'g', 'Mehl'],
		['2 Zwiebel(n)', '2', null, 'Zwiebel(n)'],
		['1/0 TL Salz', null, null, '1/0 TL Salz'],
		['1 1/0 TL Salz', null, null, '1 1/0 TL Salz']
	]) {
		assert.deepEqual(parseIngredients(line), [{ kind: 'ingredient', amount, unit, name, note: null }]);
	}
});
