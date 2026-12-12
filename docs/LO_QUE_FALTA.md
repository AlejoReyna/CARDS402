# Lo que le falta a Alexis para entregar Tarjetitas

Cierre: 15 de diciembre de 2026. pey.build dice "último día para presentar proyectos y demos" y no da hora;
tu resumen dice 23:59 hora del centro. En orden, cada paso con lo que desbloquea:

1. **Registrar el proyecto en pey.build y confirmar la hora de cierre.** Desbloquea poder entregar.
2. **Pedir por escrito al dueño de Monetta el permiso** para instalar la app y crear tarjetas de regalo en
   monetta.mx. Desbloquea la prueba del paso 3 y la demo en una tienda real.
3. **Probar `giftCardCreate` en monetta.mx** (10 minutos, con la app Shopify GraphiQL; la mutación está en
   docs/DESPLIEGUE.md, paso 2). Desbloquea saber si la demo va con la API de tarjetas o con el plan B, y
   qué se graba.
4. **Crear el repo privado y subir este código** (`git remote add origin <url> && git push -u origin main`).
   Desbloquea la liga del repositorio para el formulario. Tiene que ser un repo aparte de Clabe402, porque
   ganar cede el entregable.
5. **Correr `cdk bootstrap` y `cdk deploy -c demo_cent_mode=1`** en tu cuenta de AWS. Desbloquea la
   `ApiUrl` que piden las apps de Shopify y el webhook.
6. **Llenar el secreto `tarjetitas/app` con tu llave de pey, el `whsec_` y el `bankAccountId`, y registrar
   el webhook en el portal de pey.** Desbloquea el cobro CoDi real.
7. **Crear las 2 apps custom en el Dev Dashboard de Shopify**, poner sus `client_id` en el secreto y en los
   `.toml`, correr `shopify app deploy` e instalarlas en monetta.mx y en la tienda de desarrollo.
   Desbloquea el panel dentro del admin.
8. **Hacer el ensayo de 1 centavo** de [CHECKLIST_DEMO.md](CHECKLIST_DEMO.md). Desbloquea grabar con
   confianza: es la primera llamada real a pey y a Shopify.
9. **Grabar y subir el video** con [GUION_VIDEO.md](GUION_VIDEO.md). Desbloquea la liga del video.
10. **Llenar el formulario de pey.build** con [ENTREGA_PEY_BUILD.md](ENTREGA_PEY_BUILD.md) y las ligas.
    Esa es la entrega.
11. **Desactivar en monetta.mx las tarjetas de la demo** en cuanto termines de grabar.

Si te falta tiempo, lo mínimo que cumple lo que pide el jurado es: pasos 1, 4, 5, 6 y 7 solo con la tienda
de desarrollo, un cobro real de 1 centavo, y el video. Monetta (pasos 2 y 3) suma porque es una tienda real.
