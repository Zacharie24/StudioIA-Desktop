/* Reuses existing progress polling. No timer, extra network call or storage. */
window.PipelineClock = {
    format(seconds) {
        const n = Math.max(0, Math.floor(Number(seconds) || 0));
        return [Math.floor(n / 3600), Math.floor(n / 60) % 60, n % 60]
            .map(v => String(v).padStart(2, '0')).join(':');
    },
    update(data, anchorId) {
        const anchor = document.getElementById(anchorId);
        if (!anchor) return;
        let node = document.getElementById(anchorId + 'Clock');
        if (!node) {
            node = document.createElement('div');
            node.id = anchorId + 'Clock';
            node.className = 'mini';
            node.style.marginTop = '0.4rem';
            node.style.fontVariantNumeric = 'tabular-nums';
            anchor.insertAdjacentElement('afterend', node);
        }
        // Legacy server: show only a live estimate, never invent a finish time.
        let elapsed = data.elapsed_seconds;
        const measured = typeof elapsed === 'number';
        if (!measured && data.en_cours && data.demarre_le) elapsed = Date.now()/1000 - data.demarre_le;
        if (elapsed == null || !data.demarre_le) { node.textContent = ''; return; }
        const finished = data.termine_le != null;
        node.textContent = (finished ? 'Durée totale : ' : 'Temps écoulé : ') + this.format(elapsed) +
            ' — pauses et attentes incluses' + (!measured ? ' (estimation)' : '');
        node.title = 'Mesure du lancement à la fin de cette exécution. Ce n’est pas une estimation du temps restant.';
    },
    percent(data) {
        if (!data.en_cours && data.job_state === 'COMPLETED' && !data.erreur) return 100;
        return Math.max(0, Math.min(99, Number(data.pct) || 0));
    }
};
