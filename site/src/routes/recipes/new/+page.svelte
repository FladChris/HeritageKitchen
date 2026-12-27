<script lang="ts">
	import { cookbook } from '$lib/stores/settings.svelte';
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { guardUnsavedChanges } from '$lib/unsaved-changes';
	import * as api from '$lib/api';
	import { ApiError } from '$lib/api';
	import { auth } from '$lib/stores/auth.svelte';
	import { replacedTimeNotices } from '$lib/recipe-times';
	import type { Category, RecipeImportDraft, RecipeInput } from '$lib/types';
	import Modal from '$lib/components/Modal.svelte';
	import { parseIngredients } from '$lib/parse-ingredients';
	import RecipeFieldsForm from '$lib/components/RecipeFieldsForm.svelte';
	import PageToolbar from '$lib/components/PageToolbar.svelte';

	let categories = $state<Category[] | null>(null);
	let saving = $state(false);
	let error = $state<string | null>(null);

	const preselectedCategoryId = (() => {
		const raw = page.url.searchParams.get('category');
		const parsed = raw ? Number(raw) : null;
		return parsed && Number.isFinite(parsed) ? parsed : null;
	})();

	const initialForm: RecipeInput = {
		history: null,
		preparation_days: 1,
		day_titles: null,
		title: '',
		summary: null,
		preparation_time: null,
		cooking_time: null,
		cooking_time_max: null,
		rest_time: null,
		rest_time_max: null,
		servings: null,
		origin_person: null,
		notes: null,
		important_notes: null,
		category_id: preselectedCategoryId,
		ingredients: [],
		ingredient_groups: [],
		steps: []
	};
	let form = $state<RecipeInput>(structuredClone(initialForm));

	let preselectedCategoryName = $state<string | null>(null);
	let originalForm = $state(JSON.stringify(initialForm));
	let allowNavigation = false;
	const dirty = $derived(JSON.stringify(form) !== originalForm);

	guardUnsavedChanges(() => allowNavigation || !dirty);

	onMount(async () => {
		await auth.init();
		if (!auth.hasRole('editor')) {
			goto('/login');
			return;
		}
		try {
			categories = await api.listCategories();
			if (preselectedCategoryId) {
				preselectedCategoryName =
					categories.find((c) => c.id === preselectedCategoryId)?.name ?? null;
				if (!preselectedCategoryName) {
					form.category_id = null;
					// Normalize only the initial selection; never mark user edits as saved.
					const initial = JSON.parse(originalForm) as RecipeInput;
					initial.category_id = null;
					originalForm = JSON.stringify(initial);
				}
			}
		} catch {
			error = 'Kategorien konnten nicht geladen werden.';
		}
	});

	let fields = $state<ReturnType<typeof RecipeFieldsForm>>();

	let address = $state('');
	let importing = $state(false);
	let importError = $state<string | null>(null);
	let pending = $state<RecipeImportDraft | null>(null);
	let imports = $state(0);
	let edited = $state(false);

	async function handleImport(event: SubmitEvent) {
		event.preventDefault();
		if (saving || importing || pending || !address.trim()) return;
		importing = true;
		importError = null;
		try {
			const draft = await api.importRecipe(address.trim());
			// Check after fetching, including input still local to an editor.
			const content = { ...form, category_id: preselectedCategoryId };
			if (edited || JSON.stringify(content) !== JSON.stringify(initialForm)) {
				pending = draft;
			} else {
				applyDraft(draft);
			}
		} catch (err) {
			importError = err instanceof ApiError ? err.message : 'Import fehlgeschlagen. Du kannst das Rezept von Hand eingeben.';
		} finally {
			importing = false;
		}
	}

	function applyDraft(draft: RecipeImportDraft) {
		const ingredients: RecipeInput['ingredients'] = [];
		const groups: RecipeInput['ingredient_groups'] = [];
		for (const line of parseIngredients(draft.ingredients.join('\n'))) {
			if (line.kind === 'heading') {
				groups.push({ position: groups.length, name: [...line.name].slice(0, 150).join('') });
			} else {
				// Overlong lines continue in the note, so that the draft can be saved.
				const end = line.name.length > 150 ? line.name.lastIndexOf(' ', 150) : -1;
				const name = end > 0 ? line.name.slice(0, end) : [...line.name].slice(0, 150).join('');
				const rest = [...line.name.slice(name.length).trim()].slice(0, 255).join('');
				ingredients.push({
					position: ingredients.length, group_position: groups.at(-1)?.position ?? null,
					amount: line.amount, unit: line.unit, name, note: rest || line.note
				});
			}
		}
		form = {
			...initialForm,
			category_id: form.category_id,
			title: draft.title ?? '',
			summary: draft.summary,
			preparation_time: draft.preparation_time,
			cooking_time: draft.cooking_time,
			servings: draft.servings,
			notes: 'Quelle: ' + draft.source_url,
			ingredients,
			ingredient_groups: groups,
			steps: draft.steps.map(({ heading, instruction }, position) => ({
				position, instruction, heading,
				day: 1, is_important: false, note: null, duration_minutes: null, time_kind: null
			}))
		};
		pending = null;
		error = null;
		imports++;
	}

	async function handleSubmit(event: SubmitEvent) {
		event.preventDefault();
		if (saving || importing || pending || !categories?.length) return;
		if (!fields?.validate()) return;
		error = null;
		if (!categories.some((category) => category.id === form.category_id)) {
			error = 'Bitte wähle eine Kategorie aus.';
			return;
		}
		saving = true;
		try {
			const created = await api.createRecipe(form);
			allowNavigation = true;
			const params = new URLSearchParams({ saved: 'created' });
			if (replacedTimeNotices(created).length) params.set('timenotice', '1');
			await goto(`/recipes/${created.id}?${params}`);
		} catch (err) {
			error = err instanceof ApiError ? err.message : 'Rezept konnte nicht gespeichert werden.';
		} finally {
			saving = false;
		}
	}
</script>

<svelte:head>
	<title>Neues Rezept &middot; {cookbook.settings.cookbook_name}</title>
</svelte:head>

<PageToolbar
	backHref={preselectedCategoryId ? `/?category=${preselectedCategoryId}` : '/'}
	backLabel={preselectedCategoryName
		? `Zurück zu ${preselectedCategoryName}`
		: 'Zurück zu allen Rezepten'}
/>

<div class="page-intro">
	<h1>Neues Rezept{preselectedCategoryName ? ` in ${preselectedCategoryName}` : ''}</h1>
	<p class="muted">
		Titel und Kategorie reichen zum Speichern. Zutaten, Zubereitung, Bilder und weitere Details
		kannst du danach noch ergänzen.
	</p>
</div>

{#if error}
	<p class="alert alert-error" role="alert">{error}</p>
{/if}

<form class="card import-card" onsubmit={handleImport} aria-busy={importing}>
	<div class="field">
		<label for="recipe-address">Webadresse des Rezepts (optional)</label>
		<div class="import-row">
			<input id="recipe-address" type="url" placeholder="https://…" bind:value={address} disabled={saving || importing} required />
			<button class="btn btn-secondary" disabled={saving || importing || !address.trim()} type="submit">
				{importing ? 'Import läuft …' : 'Rezept importieren'}
			</button>
		</div>
	</div>
	{#if importError}
		<p class="alert alert-error" role="alert">{importError}</p>
	{:else if imports && !importing}
		<p class="alert alert-success" role="status">Bitte prüfe den importierten Entwurf, bevor du ihn speicherst.</p>
	{/if}
</form>

{#if pending}
	<Modal title="Eingaben ersetzen?" onclose={() => (pending = null)}>
		<p>Der Import ersetzt deine bisherigen Eingaben. Die Kategorie bleibt erhalten.</p>
		<div class="form-actions">
			<button class="btn btn-secondary" onclick={() => (pending = null)}>Abbrechen</button>
			<button class="btn btn-primary" onclick={() => pending && applyDraft(pending)}>Eingaben ersetzen</button>
		</div>
	</Modal>
{/if}

<form onsubmit={handleSubmit} oninput={(event) => { if (!(event.target instanceof HTMLSelectElement)) edited = true; }}>
	{#key imports}
		<RecipeFieldsForm bind:this={fields} bind:form {categories} imported={imports > 0} />
	{/key}

	<div class="form-actions">
		<a
			class="btn btn-secondary"
			href={preselectedCategoryId ? `/?category=${preselectedCategoryId}` : '/'}
		>
			Abbrechen
		</a>
		<button class="btn btn-primary" type="submit" disabled={saving || importing || !categories?.length}>
			{saving ? 'Speichert …' : 'Rezept speichern'}
		</button>
	</div>
</form>

<style>
	.import-card {
		padding: 1.5rem;
		margin-bottom: 1.5rem;
	}

	.import-row {
		display: flex;
		flex-wrap: wrap;
		gap: 0.75rem;
	}

	.import-row input {
		flex: 1 1 16rem;
		min-width: 0;
	}

	.page-intro {
		max-width: var(--measure);
		margin-bottom: 1.5rem;
	}
</style>
