FROM nginx:stable-alpine

COPY index.html styles.css script.js /usr/share/nginx/html/
COPY assets/ /usr/share/nginx/html/assets/
COPY privacy/ /usr/share/nginx/html/privacy/

EXPOSE 80