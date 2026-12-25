import type { Page } from "@playwright/test";
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { expect, newThread, test } from "./helpers/chatStack";

/** A real photo that says where it was taken, in the place where phones write it. */
async function photo(page: Page): Promise<Buffer> {
  const url = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    [canvas.width, canvas.height] = [2400, 3000];
    const context = canvas.getContext("2d") as CanvasRenderingContext2D;
    context.fillStyle = "teal";
    context.fillRect(0, 0, 2400, 3000);
    return canvas.toDataURL("image/jpeg");
  });
  const jpeg = Buffer.from(url.split(",")[1], "base64");
  const secret = Buffer.from("Exif\0\0LUGAR-SECRETO");
  const header = Buffer.from([0xff, 0xe1, 0, secret.length + 2]);
  return Buffer.concat([jpeg.subarray(0, 2), header, secret, jpeg.subarray(2)]);
}

test.describe("Showing images to the agent, against the real servers", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`attach, send and enlarge in ${theme}`, async ({ page, stack }, info) => {
      const guard = attachConsoleGuard(page);
      const shot = (name: string) => page.screenshot({ path: `test-results/images-${name}-${theme}-${info.project.name}.png` });
      await page.addInitScript((value) => localStorage.setItem("kband.theme", value), theme);
      await page.goto(`${stack.url}/chat/nuevo`);
      await expect(page.getByRole("button", { name: "Adjuntar imágenes" })).toBeVisible();
      const capture = await page.screenshot();
      const chooser = page.waitForEvent("filechooser");
      await page.getByRole("button", { name: "Adjuntar imágenes" }).click();
      await (await chooser).setFiles([
        { name: "captura.png", mimeType: "image/png", buffer: capture },
        { name: "foto.jpg", mimeType: "image/jpeg", buffer: await photo(page) },
      ]);
      const attached = page.getByRole("list", { name: "Imágenes adjuntas" }).getByRole("img");
      await expect(attached).toHaveCount(2);
      await page.reload();
      await expect(attached).toHaveCount(2);
      await page.getByRole("textbox", { name: "Mensaje" }).fill("¿Qué falla en esta pantalla?");
      await expectHealthyView(page, `images-attached-${theme}`, guard);
      await shot("attached");

      await page.getByRole("button", { name: "Enviar", exact: true }).click();
      await page.waitForURL(/\/chat\/[0-9a-f]{32}$/);
      await expect(page.getByText(/Veo 2 con fake\/con-vista: image\/jpeg:\d+ image\/jpeg:\d+/)).toBeVisible();
      await expect(page.getByText("Este hilo sigue con con-vista, un modelo que ve imágenes.")).toBeVisible();
      await expect(page.getByText(/^Listo/)).toBeVisible();
      const sent = page.getByRole("list", { name: "Conversación" }).getByRole("img");
      await expect(sent).toHaveCount(2);
      const natural = await sent.evaluateAll((all) => all.map((e) => (e as HTMLImageElement).naturalWidth));
      expect(natural.every((width) => width > 300 && width <= 1600)).toBe(true);
      await expectHealthyView(page, `images-sent-${theme}`, guard);
      await shot("sent");

      // What left the phone does not say where the photo was taken.
      const stored = await sent.evaluateAll((all) =>
        Promise.all(all.map(async (e) => (await fetch((e as HTMLImageElement).src)).text())));
      expect(stored.join("")).not.toContain("LUGAR-SECRETO");

      await page.getByRole("button", { name: "Ver imagen 1" }).click();
      await expect(page.getByAltText("Imagen ampliada")).toBeVisible();
      await expectHealthyView(page, `images-view-${theme}`, guard);
      await shot("view");
      await page.getByRole("button", { name: "Cerrar" }).click();
      await expect(page.getByAltText("Imagen ampliada")).toBeHidden();
    });
  }

  test("an image without words survives a cut and arrives once", async ({ page, stack }) => {
    const id = await newThread(page, stack, "hola");
    await expect(page.getByText(/^Listo/)).toBeVisible();
    await page.getByTestId("image-picker").setInputFiles({ name: "a.png", mimeType: "image/png", buffer: await page.screenshot() });
    await expect(page.getByRole("list", { name: "Imágenes adjuntas" }).getByRole("img")).toHaveCount(1);
    stack.cut();
    await page.getByRole("button", { name: "Enviar", exact: true }).click();
    await expect(page.getByRole("button", { name: "Reenviar" })).toBeVisible();
    stack.restore();
    await page.reload();
    await page.getByRole("button", { name: "Reenviar" }).click();
    await expect(page.getByText(/Veo 1 con/)).toBeVisible();
    await stack.finished(id);
    const { items } = await stack.items(id);
    expect(items.filter(({ kind }) => kind === "user")).toHaveLength(2);
  });
});
