const form = document.getElementById('submit-form');
const editor = form.elements.custom_student_code;
const statusMessage = document.getElementById('submit-status');
const submitButton = form.querySelector('button[type="submit"]');

form.addEventListener('submit', (event) => {
    if (!editor.value.trim() && !form.elements.code_file.files.length) {
        event.preventDefault();
        statusMessage.textContent = 'Escreva seu código ou selecione um arquivo .py.';
        editor.focus();
        return;
    }
    submitButton.disabled = true;
    statusMessage.textContent = 'Corrigindo sua solução…';
});

window.addEventListener('pageshow', () => {
    submitButton.disabled = false;
    statusMessage.textContent = '';
});
