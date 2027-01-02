<?PHP
/* Saves the settings page and restarts the node. Unraid's webGui checks the login and the CSRF
   token of every POST before this runs; the check here covers a webGui that leaves the token. */
$var = @parse_ini_file('/var/local/emhttp/var.ini');
if ($_SERVER['REQUEST_METHOD'] !== 'POST' || (isset($_POST['csrf_token']) && $_POST['csrf_token'] !== ($var['csrf_token'] ?? null))) {
    http_response_code(403);
    exit;
}
$conf = '/boot/config/plugins/topcoat';
$lines = fn($s) => implode("\n", array_filter(array_map('trim', preg_split('/\R/', (string)$s)), 'strlen')) . "\n";
$data = trim((string)($_POST['data'] ?? ''));
if (!preg_match('#^/[^"\r\n]*$#', $data)) {
    echo 'The data folder must be an absolute path.';
    exit;
}
@mkdir($conf, 0700, true);
file_put_contents("$conf/topcoat.cfg", "DATA=\"$data\"\n");
file_put_contents("$conf/read.list", $lines($_POST['read'] ?? ''));
file_put_contents("$conf/write.list", $lines($_POST['write'] ?? ''));
echo '<pre>' . htmlspecialchars((string)shell_exec('/usr/local/emhttp/plugins/topcoat/scripts/topcoat.sh restart 2>&1')) . '</pre>';
