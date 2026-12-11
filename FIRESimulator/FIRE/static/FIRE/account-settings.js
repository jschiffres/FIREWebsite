(() => {
    const workspace = document.querySelector('.settings-workspace');
    const panels = Array.from(workspace.querySelectorAll('.settings-cards > section'));
    const links = workspace.querySelectorAll('nav[aria-label="Account settings"] a');

    function showPanel(id, focus) {
        const target = document.getElementById(id);
        const selected = panels.find(panel => panel.contains(target)) || panels[0];
        panels.forEach(panel => { panel.hidden = panel !== selected; });
        links.forEach(link => {
            if (link.hash === '#' + selected.id) link.setAttribute('aria-current', 'location');
            else link.removeAttribute('aria-current');
        });
        if (focus) {
            const section = target && selected.contains(target) ? target : selected;
            section.focus({preventScroll: true});
            section.scrollIntoView({block: 'start'});
        }
    }

    const errorPanel = workspace.dataset.errorPanel;
    if (errorPanel) history.replaceState(history.state, '', '#' + errorPanel);
    const checkoutReturn = ['success', 'cancelled'].includes(new URLSearchParams(location.search).get('checkout'));
    showPanel(location.hash.slice(1) || (checkoutReturn ? 'membership' : 'info'), Boolean(location.hash));
    window.addEventListener('hashchange', () => showPanel(location.hash.slice(1), true));
})();
