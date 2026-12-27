export type ParsedLine = { kind: 'heading'; name: string } | { kind: 'ingredient'; amount: string | null; unit: string | null; name: string; note: string | null };

const units: Record<string, string> = {
	prisen: 'Prise', zehe: 'Zehe', zehen: 'Zehe',
	dosen: 'Dose', tassen: 'Tasse', stange: 'Stange', stangen: 'Stange', scheibe: 'Scheibe', scheiben: 'Scheibe',
	zweig: 'Zweig', zweige: 'Zweig', 'stk.': 'Stück', 'pkg.': 'Päckchen',
	pck: 'Päckchen', esslöffel: 'EL', teelöffel: 'TL', 'el.': 'EL', 'tl.': 'TL',
	g: 'g', kg: 'kg', ml: 'ml', l: 'l', el: 'EL', tl: 'TL', prise: 'Prise', stück: 'Stück', päckchen: 'Päckchen', 'pck.': 'Päckchen', pkg: 'Päckchen', blatt: 'Blatt', tropfen: 'Tropfen', bund: 'Bund', dose: 'Dose', becher: 'Becher', glas: 'Glas', tasse: 'Tasse', paket: 'Paket', pakete: 'Pakete'
};

const quantity = /(?:\d+\s+)?\d+\/\d+|\d*\s*[¼½¾⅐-⅞]|\d+(?:[,.]\d+)?/.source;
const amountPattern = new RegExp('^(' + quantity + ')(?:\\s*[-–]\\s*(' + quantity + '))?\\s+(.+)$');

function number(value: string): number {
	value = value.replace(/[¼½¾⅐-⅞]/, (symbol) => ' ' + symbol.normalize('NFKC').replace('⁄', '/')).trim();
	if (value.includes('/')) {
		const [fraction, whole = '0'] = value.split(/\s+/).reverse();
		const [top, bottom] = fraction.split('/').map(Number);
		return bottom ? Number(whole) + top / bottom : NaN;
	}
	return Number(value.replace(',', '.'));
}

function knownUnit(value: string): string | null {
	// Recipe websites write open plurals as "Prise(n)", "Stange/n" or "Zweig/e".
	const key = value.toLowerCase().replace(/(?:\([ne]\)|\/[ne])$/, '');
	return Object.hasOwn(units, key) ? units[key] : null;
}

export function parseIngredients(text: string): ParsedLine[] {
	return text.split(/\r?\n/).map((line): ParsedLine | null => {
		const value = line
			.trim()
			.replace(/^(\d[\d.,\s–-]*)(?<=\d)(kg|g|ml|l|el|tl)(?=\s)/i, '$1 $2')
			// "1.000 g" is a German thousands separator, while "1.500 kg" stays a decimal number.
			.replace(/^\d[\d.,\s–-]*(?=\s(?:g|ml)\s)/i, (amounts) =>
				amounts.replace(/(?<![\d.,])([1-9]\d{0,2})\.(\d{3})(?![\d.,])/g, '$1$2')
			);
		if (!value) return null;
		const heading = /^(?:Name:\s*)?(.+):$/i.exec(value);
		if (heading) return { kind: 'heading', name: heading[1].trim() };
		const note = /^(etwas|nach Geschmack)\s+(.+)$/i.exec(value);
		if (note) return { kind: 'ingredient', amount: null, unit: null, name: note[2], note: note[1] };
		const optional = /^n\.\s?B\.\s+(.+)$/i.exec(value);
		if (optional) return { kind: 'ingredient', amount: null, unit: null, name: optional[1], note: 'nach Belieben' };
		const amount = amountPattern.exec(value);
		if (!amount) return { kind: 'ingredient', amount: null, unit: null, name: value, note: null };
		const rest = amount[3];
		const unit = /^([^\s]+)\s+(.+)$/.exec(rest);
		const parsed = Math.max(number(amount[1]), amount[2] ? number(amount[2]) : 0);
		if (!Number.isFinite(parsed)) return { kind: 'ingredient', amount: null, unit: null, name: value, note: null };
		const result = String(parsed);
		const known = unit && knownUnit(unit[1]);
		if (!known) return { kind: 'ingredient', amount: result, unit: null, name: rest, note: null };
		return { kind: 'ingredient', amount: result, unit: known, name: unit[2], note: null };
	}).filter((line): line is ParsedLine => line !== null);
}
