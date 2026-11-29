<?php
declare(strict_types=1);

require_once __DIR__ . '/../config.php';
require_once __DIR__ . '/../app/auth.php';

start_admin_session();

if (($_SESSION['role'] ?? null) === 'ADMIN') {
    header('Location: dashboard.php');
    exit;
}

$errorMessage = '';
if ($_SERVER['REQUEST_METHOD'] === 'POST') {
    $username = trim((string) ($_POST['username'] ?? ''));
    $password = (string) ($_POST['password'] ?? '');

    if (!valid_csrf_token($_POST['csrf_token'] ?? null)) {
        $errorMessage = 'Your session expired. Please try signing in again.';
    } elseif (
        hash_equals(INKLEARN_ADMIN_USERNAME, $username)
        && hash_equals(INKLEARN_ADMIN_PASSWORD, $password)
    ) {
        session_regenerate_id(true);
        $_SESSION['role'] = 'ADMIN';
        $_SESSION['display_name'] = 'INKO Administrator';
        header('Location: dashboard.php');
        exit;
    } else {
        $errorMessage = 'The username or password was not recognized.';
    }
}
?>
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta name="theme-color" content="#101b26">
    <title>Admin sign in — INKO</title>
    <link rel="stylesheet" href="../assets/css/site.css">
</head>
<body class="admin-page login-page">
    <header class="site-header admin-header">
        <a class="brand" href="../index.php" aria-label="INKO home">
            <span class="brand-mark" aria-hidden="true">I</span><span>INKO<span class="brand-period">.</span></span>
        </a>
        <a class="text-link" href="../index.php">← Back to INKO</a>
    </header>
    <main class="login-layout">
        <section class="login-story">
            <p class="eyebrow">INKO / PRIVATE WORKSPACE</p>
            <h1>Production,<br>with <em>perspective.</em></h1>
            <p>A private space for exploring production signals and the future of incremental learning at INKO.</p>
            <div class="login-story-mark">I<span>.</span></div>
        </section>
        <section class="login-card" aria-labelledby="login-title">
            <p class="eyebrow eyebrow-dark">ADMINISTRATOR ACCESS</p>
            <h2 id="login-title">Welcome back.</h2>
            <p class="muted-copy">Sign in to open the model workspace.</p>
            <?php if ($errorMessage !== ''): ?>
                <div class="form-error" role="alert"><?= htmlspecialchars($errorMessage, ENT_QUOTES, 'UTF-8') ?></div>
            <?php endif; ?>
            <form method="post" action="login.php">
                <input type="hidden" name="csrf_token" value="<?= htmlspecialchars(csrf_token(), ENT_QUOTES, 'UTF-8') ?>">
                <label for="username">Username</label>
                <input id="username" name="username" type="text" autocomplete="username" maxlength="80" required>
                <label for="password">Password</label>
                <input id="password" name="password" type="password" autocomplete="current-password" maxlength="200" required>
                <button class="button button-dark login-submit" type="submit">Sign in <span aria-hidden="true">↗</span></button>
            </form>
            <p class="login-disclaimer">Local demo: <code>admin</code> / <code>inkolearn-demo</code>. Configure environment credentials before use outside a local demonstration.</p>
        </section>
    </main>
    <footer class="site-footer admin-footer">
        <a class="brand footer-brand" href="../index.php"><span class="brand-mark" aria-hidden="true">I</span><span>INKO<span class="brand-period">.</span></span></a>
        <span>Private workspace · Demonstration build</span>
    </footer>
</body>
</html>
