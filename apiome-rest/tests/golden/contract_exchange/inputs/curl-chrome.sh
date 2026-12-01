curl 'https://shop.example.com/api/pets' \
  -H 'accept: application/json' \
  -H 'content-type: application/json' \
  -b 'session=s1; theme=dark' \
  -H $'x-note: it\'s a \u00e9 test' \
  --data-raw $'{"name":"Rex","tag":"dog"}' \
  --compressed
