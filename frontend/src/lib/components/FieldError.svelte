<script lang="ts">
	let { id, testid, message }: { id?: string; testid: string; message: string } = $props();
</script>

<p {id} class="font-semibold text-red-800" role="alert" data-testid={testid}>{message}</p>
