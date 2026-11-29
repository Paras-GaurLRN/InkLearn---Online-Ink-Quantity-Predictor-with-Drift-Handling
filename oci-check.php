<?php

header('Content-Type: text/plain; charset=utf-8');

echo 'PHP version: ', PHP_VERSION, PHP_EOL;
echo 'Loaded php.ini: ', php_ini_loaded_file() ?: '(none)', PHP_EOL;

echo 'OCI8 loaded: ',
    extension_loaded('oci8') ? 'YES' : 'NO',
    PHP_EOL;

if (extension_loaded('oci8')) {
    echo 'OCI8 version: ', phpversion('oci8'), PHP_EOL;
    echo 'DB user env: ', (getenv('INKLEARN_DB_USERNAME') ?: 'default (inkolearn)'), PHP_EOL;
    echo 'DB pass set in Apache: ', (getenv('INKLEARN_DB_PASSWORD') !== false && getenv('INKLEARN_DB_PASSWORD') !== '' ? 'YES' : 'NO'), PHP_EOL;
    echo 'DB connect str: ', (getenv('INKLEARN_DB_CONNECT_STRING') ?: 'default (//127.0.0.1:1521/XE)'), PHP_EOL;
}
