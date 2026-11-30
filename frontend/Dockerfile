# Static frontend served by nginx (non-root image, listens on 8080).
FROM nginxinc/nginx-unprivileged:1.29-alpine
# Pick up Alpine security fixes released after the base image was built (CI fails on fixable CRITICALs).
# CI passes the current week as PATCH_WEEK, otherwise the layer cache would keep the first result forever.
ARG PATCH_WEEK=none
USER root
RUN echo "patch level: ${PATCH_WEEK}" && apk upgrade --no-cache
USER 101
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY public/ /usr/share/nginx/html/
EXPOSE 8080
