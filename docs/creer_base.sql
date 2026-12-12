-- Création de l'utilisateur et de la base PostgreSQL de l'ERP Kode eBPx.
-- À exécuter une seule fois avec le compte « postgres » (psql ou pgAdmin › Query Tool).
-- Remplacez « kode » (mot de passe) par un mot de passe solide, et reportez-le dans config.env.
CREATE USER kode WITH PASSWORD 'kode';
CREATE DATABASE kode_ebpx OWNER kode ENCODING 'UTF8' TEMPLATE template0;
