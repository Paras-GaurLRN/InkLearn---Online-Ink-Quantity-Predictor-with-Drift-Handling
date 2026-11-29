<?php
declare(strict_types=1);

// Local demonstration credentials. Configure these as Apache environment
// variables before exposing the site beyond a trusted local machine.
define('INKLEARN_ADMIN_USERNAME', getenv('INKLEARN_ADMIN_USERNAME') ?: 'admin');
define('INKLEARN_ADMIN_PASSWORD', getenv('INKLEARN_ADMIN_PASSWORD') ?: 'inkolearn-demo');

define('INKLEARN_DB_USERNAME', getenv('INKLEARN_DB_USERNAME') ?: 'inkolearn');
define('INKLEARN_DB_PASSWORD', getenv('INKLEARN_DB_PASSWORD') ?: 'inkolearn');
define('INKLEARN_DB_CONNECT_STRING', getenv('INKLEARN_DB_CONNECT_STRING') ?: '//127.0.0.1:1521/XE');
